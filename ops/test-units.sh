#!/bin/bash
set -eu
cd "$(dirname "$0")"
require() { local file=$1; shift; for line in "$@"; do grep -Fxq -- "$line" "$file" || { echo "Missing $line in $file" >&2; exit 1; }; done; }
case ${1:-} in
app)
    require odb-app@.service 'SystemCallErrorNumber=EPERM'
    require odb-app@.service 'InaccessiblePaths=/tmp /var/tmp' 'TemporaryFileSystem=/mnt:size=64M,nr_inodes=8192,mode=1777' 'Environment=PORT=3000 HOST=127.0.0.1 NODE_ENV=production HOME=/mnt TMPDIR=/mnt TMP=/mnt TEMP=/mnt'
    require odb-app@.service 'PrivateNetwork=yes' 'PrivateUsers=yes' 'DynamicUser=yes' 'PrivateIPC=yes' 'ProtectSystem=strict' 'NoNewPrivileges=yes' 'CapabilityBoundingSet=' 'RootDirectory=/opt/opendevbase/runtime' 'BindReadOnlyPaths=/var/lib/opendevbase/mounts/%i:/app' 'RestrictNamespaces=yes' 'StandardOutput=null' 'StandardError=null' 'ExecStart=/usr/bin/npm --offline start';;
proxy)
    require odb-web@.service 'InaccessiblePaths=/tmp /var/tmp'
    require odb-web@.socket 'ListenStream=/run/odb-sites/%i.sock' 'SocketMode=0660' 'SocketUser=root' 'SocketGroup=caddy' 'RemoveOnStop=yes'
    require odb-web@.service 'JoinsNamespaceOf=odb-app@%i.service' 'After=odb-app@%i.service' 'PartOf=odb-app@%i.service' 'Requires=odb-app@%i.service' 'PrivateNetwork=yes' 'DynamicUser=yes' 'ExecStart=/usr/lib/systemd/systemd-socket-proxyd 127.0.0.1:3000';;
*) echo 'usage: test-units.sh app|proxy' >&2; exit 2;;
esac
printf '%s isolation contract OK\n' "$1"
