import { serve } from '../../base/common/bootstrap.mjs';
import { delegation } from '../../base/domain/accounts/delegation.mjs';
import { localization } from '../../base/domain/localization/bundle.mjs';
import { schedule } from '../../base/domain/notifications/jobs.mjs';
import { checkReleases } from '../../base/domain/platform/updates.mjs';

const name = process.env.MYSCOUTEE_ASSEMBLY;
if (!name || !/^[a-z][a-z0-9-]*$/.test(name)) throw new Error('Invalid service name');
const service = await import('./domain/' + name + '/assembly.mjs');
await serve(async (app) => {
  delegation(app, name);
  localization(app, service.exposeCatalog === true);
  for (const register of service.modules) register(app);
  schedule(app, service.jobs ?? {}, checkReleases);
});
