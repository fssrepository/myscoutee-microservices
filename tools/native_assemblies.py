"""Build the configured service entry points against the product and Base sources."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from runtime_config import BACKEND, BUILD, CONFIG, LANGUAGE, SHELL, SUPPORT

APP = BACKEND / 'server/app' / LANGUAGE
BASE = Path(os.environ.get('MYSCOUTEE_BASE_SOURCE', BACKEND.parent / 'myscoutee-base')).resolve()
OUT = BUILD / LANGUAGE
RECIPE = BACKEND / 'server/docker/images/server' / LANGUAGE / 'prod/Dockerfile'


def link(target, source):
    source = source.resolve(strict=True)
    if target.is_symlink() and target.resolve() == source:
        return
    if target.is_symlink():
        target.unlink()
    target.symlink_to(source)


def generate(path, text):
    if not path.exists() or path.read_text() != text:
        path.write_text(text)


def build_go(names):
    manifest = (APP / 'go.mod').read_text()
    # Resolve relative to the product checkout, also when server/app is a submodule.
    location = json.dumps(str(BASE / 'server/go'))
    manifest = manifest.replace('=> ../../myscoutee-base/server/go', '=> ' + location)
    generate(OUT / 'go.mod', manifest)
    link(OUT / 'go.sum', APP / 'go.sum')
    for folder in ('common', 'domain'):
        if (APP / folder).is_dir():
            link(OUT / folder, APP / folder)
    for name in names:
        package = OUT / name
        package.mkdir(exist_ok=True)
        for src in (SUPPORT / 'go').glob('*.go'):
            if not src.name.endswith('_test.go'):
                link(package / src.name, src)
        generate(package / 'name.go', 'package main\nconst serviceName = ' + json.dumps(name) + '\n')
        link(package / 'assembly.go', SHELL / 'go' / name / 'main.go')
        subprocess.run(['go', 'build', '-mod=readonly', '-trimpath', '-buildvcs=false',
                        '-o', str(package / 'libs/server'), './' + name], cwd=OUT,
                       env={**os.environ, 'CGO_ENABLED': '0', 'GOWORK': 'off'}, check=True)


def build_rust(names):
    # Share Cargo's actual dependency graph and lock with the monolith. Only
    # the assembly crate enables distributed transports and links the host.
    manifest = (APP / 'Cargo.toml').read_text()
    location = json.dumps(str(BASE / 'server/rust'))
    manifest = manifest.replace('path = "../../myscoutee-base/server/rust"',
                                'path = ' + location)
    manifest = manifest.replace('[package]', '[package]\nautobins = false')
    manifest += '\n[lib]\nname = "product"\npath = "lib.rs"\n'
    modules = []
    for folder in ('common', 'domain'):
        path = APP / 'src' / folder / 'mod.rs'
        if path.is_file():
            modules.append(f'#[path = {json.dumps(str(path))}] pub mod {folder};')
    generate(OUT / 'lib.rs', '\n'.join(modules) + '\n')
    for name in names:
        package = OUT / name
        package.mkdir(exist_ok=True)
        link(package / 'main.rs', SUPPORT / 'rust/src/main.rs')
        link(package / 'assembly.rs', SHELL / 'rust' / (name + '.rs'))
        link(package / 'metrics.rs', SUPPORT / 'rust/src/metrics.rs')
        manifest += f'\n[[bin]]\nname = "{name}"\npath = "{name}/main.rs"\n'
    generate(OUT / 'Cargo.toml', manifest)
    link(OUT / 'Cargo.lock', APP / 'Cargo.lock')
    subprocess.run(['cargo', 'build', '--locked', '--release', '--bins', '--features', 'transport'], cwd=OUT, check=True)
    target = Path(os.environ.get('CARGO_TARGET_DIR', 'target'))
    for name in names:
        shutil.copyfile(OUT / target / 'release' / name, OUT / name / 'libs/server')


def build_runtime(assemblies, project):
    """Export the language-specific application once for all selected service images."""
    source = BACKEND / 'server'
    build_recipe = RECIPE.parent.parent / 'e2e/Dockerfile'
    if not build_recipe.is_file() or not APP.is_dir():
        raise FileNotFoundError(f'Missing {LANGUAGE} template runtime')
    OUT.mkdir(parents=True, exist_ok=True)
    context = OUT / 'application/libs'
    context.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUT) as directory:
        subprocess.run(['docker', 'buildx', 'build', '--target', 'artifact',
                        '--build-context', f'server-base={BASE / "server" / LANGUAGE}',
                        '--file', build_recipe, '--output', 'type=local,dest=' + directory,
                        '.'], cwd=source, check=True)
        if not (Path(directory) / 'server/app' / LANGUAGE).is_dir():
            raise ValueError(f'Incomplete {LANGUAGE} application')
        if context.exists():
            shutil.rmtree(context)
        Path(directory).rename(context)
    files = {'recipe': str(RECIPE), 'buildRecipe': str(build_recipe)}
    # Include the dependency locks, resolved modules and shared resources in
    # the assembly identity. The caller hashes each common file only once.
    files.update({p.relative_to(context).as_posix(): str(p)
                  for p in (context / 'server').rglob('*') if p.is_file()})
    return {name: {'service': name, 'properties': {
                'language': LANGUAGE, 'project': project, 'domains': service['domains']},
            'files': files, 'context': str(context)} for name, service in assemblies.items()}


def compile_services(assemblies):
    project = json.loads((SHELL / 'assemblies.json').read_text())['projectName']
    if not (BASE / 'server' / LANGUAGE).is_dir():
        raise FileNotFoundError(f'Missing {LANGUAGE} Base checkout at {BASE}')
    for name in assemblies:
        if not re.fullmatch('[a-z][a-z0-9-]*', name):
            raise ValueError(f'Unsafe service name: {name}')
        if LANGUAGE not in ('go', 'rust'):
            continue
        entry = SHELL / LANGUAGE / (Path(name) / 'main.go' if LANGUAGE == 'go' else name + '.rs')
        if not entry.is_file():
            raise FileNotFoundError(f'Missing {LANGUAGE} assembly: {entry}')
        (OUT / name / 'libs').mkdir(parents=True, exist_ok=True)
    if LANGUAGE == 'go':
        build_go(assemblies)
    elif LANGUAGE == 'rust':
        build_rust(assemblies)
    else:
        return build_runtime(assemblies, project)
    manifests = {}
    for name, service in assemblies.items():
        binary = OUT / name / 'libs/server'
        binary.chmod(0o755)
        manifests[name] = {'service': name, 'properties': {
            'language': LANGUAGE, 'project': project, 'domains': service['domains']},
            'files': {'executable': str(binary), 'recipe': str(RECIPE)}}
    return manifests
