set -euo pipefail
test "${PWD##*/}" = 5.7D
mkdir "$HOME/${PWD##*/}"
mkdir -p evidence
exec > evidence/host.txt 2>&1
date -Iseconds
df -h . "$HOME"
free -h
uptime
python3 --version
ps -C gem5.opt -o pid,stat,comm || true
cd ../5.7C
for h in validation firmware regression external;do
sha256sum --quiet -c "$h.sha256"
echo "$h PASS"
done
sha256sum delivery/test-*/SOC57C-repro.zip
