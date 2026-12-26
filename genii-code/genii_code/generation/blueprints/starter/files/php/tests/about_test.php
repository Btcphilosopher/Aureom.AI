<?php
declare(strict_types=1);

require __DIR__ . "/../src/about.php";

echo "1..1\n";
$ok = about() === "@{dist} 0.1.0";
echo ($ok ? "ok" : "not ok") . " 1 - about names the project\n";
exit($ok ? 0 : 1);
