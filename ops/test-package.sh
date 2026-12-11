set -eu
grep -Fxq 'User=odb-panel' ops/odb-panel.service
grep -Fxq 'ExecStart=/usr/bin/node /opt/opendevbase/server/panel-main.js' ops/odb-panel.service
grep -Fq 'reverse_proxy 127.0.0.1:3100' ops/Caddyfile
grep -Fq 'email {$ODB_ACME_EMAIL}' ops/Caddyfile
grep -Fxq '[Unit]' ops/odb-autoupdate.service
grep -Fxq 'Type=oneshot' ops/odb-autoupdate.service
grep -Fxq 'ExecStart=/opt/opendevbase/ops/autoupdate.py' ops/odb-autoupdate.service
grep -Fxq 'OnUnitInactiveSec=10min' ops/odb-autoupdate.timer
grep -Fxq 'WantedBy=timers.target' ops/odb-autoupdate.timer
echo 'production wiring OK' 
