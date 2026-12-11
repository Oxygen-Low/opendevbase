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
grep -Fq 'odb-autoupdate.timer' docs/ubuntu.md
grep -Fq 'update_repo' docs/ubuntu.md
grep -Fxq 'install -m 0755 ops/autoupdate.py /opt/opendevbase/ops/autoupdate.py' docs/ubuntu.md
echo 'production wiring OK' 
