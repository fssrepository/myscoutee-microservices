<?php
declare(strict_types=1);
namespace MyScoutee;
require __DIR__ . "/../../vendor/autoload.php";
require __DIR__ . "/../../base/common/modules.php";
require __DIR__ . "/../../base/domain/accounts/delegation.php";

$name = getenv("MYSCOUTEE_ASSEMBLY");
if (!$name || !preg_match('/^[a-z][a-z0-9-]*$/D', $name)) {
    throw new \LogicException("Invalid service name");
}
$service = require __DIR__ . "/domain/" . $name . "/assembly.php";
scheduleJobs($service["jobs"] ?? []);
serve(function (Server $app) use ($name, $service) {
    $app->delegation = new Delegation($name);
    foreach ($service["modules"] as $register) {
        $register($app);
    }
});
