set -eu
export PYTHONDONTWRITEBYTECODE=1
date -Is; df -h . ~; free -h; uptime
sha256sum --quiet -c regress.sha256
sha256sum --quiet -c firmware.sha256
sha256sum --quiet -c external.sha256
cd ../5.7E
sha256sum --quiet -c frozen.sha256
sha256sum --quiet -c regress.sha256
sha256sum --quiet -c firmware.sha256
sha256sum --quiet -c external.sha256
sha256sum *.zip
echo 'E frozen and dependency manifests checked'
date -Is
