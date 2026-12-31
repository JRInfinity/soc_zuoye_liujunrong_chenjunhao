set -euo pipefail
test "${PWD##*/}" = 5.7E
mkdir "$HOME/${PWD##*/}"
exec >evidence/host.txt 2>&1
date -Is
df -h . "$HOME"
free -h
nproc
uptime
python3 --version
ps -C gem5.opt -o pid,stat,comm || true
cd ../5.7D
for h in regress firmware frozen external;do sha256sum --quiet -c "$h.sha256";echo "$h PASS";done
sha256sum delivery/test-*/SOC57D-repro.zip
