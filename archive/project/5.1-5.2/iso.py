from pathlib import Path
b = Path('../4.4B')
for f in ['isolate.sh','build.sh']:
 s=(b/f).read_text().replace('4.3A',b.name).replace('5c4da210a628f6e59dce6830a77b03c8736fd0bbf3211cead63664a98d9eb03d','7a44fe1dfe604938f9088c2fdf0456db5f490b729a70f916568135b0b10bb51f').replace('python3 patch_model.py','test -e "$batch/patched.ok" || exit 2').replace('PYTHONDONTWRITEBYTECODE=1','PYTHONDONTWRITEBYTECODE=1').replace('  "${command[@]}"','  "${command[@]}"')
 Path(f).write_text(s)
