"""Configure the isolated Python driver; preserve exact changes against verified 4.4A."""
import difflib
from pathlib import Path

BATCH=Path(__file__).resolve().parent
REF=BATCH.parent/"4.4A"

def changed(text,old,new):
    assert text.count(old)==1,old
    return text.replace(old,new)

def system(text):
    text=changed(text,"from pulse_driver import PulseDriver","""from pulse_driver import PulseDriver
from address_layout import configure, POOL_PAGES, NPU_POOL_PAGES
from schedule import LAYOUTS""")
    text=changed(text,'    args = parser.parse_args()', '''    parser.add_argument("--layout", choices=("off","contiguous",*LAYOUTS), default="off")
    parser.add_argument("--cpu0-binary", type=Path)
    parser.add_argument("--map-probe", choices=("","ring","chain"), default="")
    args = parser.parse_args()''')
    text=changed(text,'args.roi_ticks != 10_000_000_000\n            or args.roi_slices != 100',
                      'args.roi_ticks != ({"ring":300,"chain":200}.get(args.map_probe,10000))*1_000_000\n            or args.roi_slices != args.roi_ticks//100_000_000')
    text=changed(text,"    cpus = [RiscvO3CPU",'''    if args.cpu0_binary:
        assert args.layout in LAYOUTS
        binaries[0] = str(args.cpu0_binary.resolve())
    elif args.layout in LAYOUTS:
        raise RuntimeError("Address-layout runs require the mapped CPU0 program")
    cpus = [RiscvO3CPU''')
    text=changed(text,"            reserved_pages=args.reserved_pages,",
        '''            reserved_pages=args.reserved_pages,
            trial_pool_pages=POOL_PAGES if index == 0 and args.layout in LAYOUTS else 0,
            trial_npu_pages=NPU_POOL_PAGES if index == 0 and args.layout in LAYOUTS else 0,
            verify_ring_file=str(out / f"ring{index}.bin") if args.map_probe=="ring" else "",''')
    text=changed(text,"    m5.instantiate()","""    m5.instantiate()
    maps = configure(args.layout,npus,system,cpus,out)
    (out / "mapping.json").write_text(json.dumps(maps,indent=2)+"\\n")""")
    text=changed(text,'    info.update(pulse_input=', '''    if args.map_probe == "ring":
        assert [npu.verifiedRingSlots() for npu in npus] == [64,64]
    info.update(mapping_layout=args.layout,mapping_probe=args.map_probe,
                first_dma_bases=[int(npu.physicalBase()) for npu in npus])
    info.update(pulse_input=''')
    return text

def driver(text):
    text=changed(text,"        assert args.roi_ticks == ROI * US\n        hard, fine = sample_offsets(args.pulse_input)",
        "        hard, fine = sample_offsets(args.pulse_input,args.roi_ticks//US)")
    return text

def main():
    diff=[]
    for name,change in (("system_pulse.py",system),("pulse_driver.py",driver)):
        old=(REF/name).read_text()
        new=change(old)
        (BATCH/name).write_text(new)
        diff.extend(difflib.unified_diff(old.splitlines(True),new.splitlines(True),
            fromfile="a/"+name,tofile="b/"+name))
    (BATCH/"configuration.patch").write_text("".join(diff))

if __name__=="__main__":
    main()
