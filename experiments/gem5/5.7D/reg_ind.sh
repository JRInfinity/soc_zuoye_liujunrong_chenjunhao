set -eu
while ! test -e jobs/rerun-batch.exit; do sleep 4; done
test "$(cat jobs/rerun-batch.exit)" = 0
python3 -B reviewD/audit57d.py regression --jobs 2 --output regression-review-01
