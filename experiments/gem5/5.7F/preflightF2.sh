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
echo '3120dc9426a73a320988855945dff0edc7496951238349f8e9a78dbd3975a870  delivery/test-batch-zfdg3sls/SOC57E-repro.zip'|sha256sum -c -
echo 'E frozen and dependency manifests checked'
date -Is
