"""Adapt the previously verified, independent snapshot reconstruction to this matrix."""
from plan import C43, BATCH
from prepare import checked_replace

def main():
    text = (C43 / "audit_control.py").read_text()
    edits = [
        ('from plan import BATCH,EPOCH,US','from plan import BATCH,EPOCH,US,LIVE,REPLAY,WIDTHS,thresholds'),
        ('    adaptive=mode in ("demand","hybrid","alert")',
         '    adaptive=mode in LIVE\n'
         '    hybrid_mode=adaptive and mode not in WIDTHS\n'
         '    stop_targets=thresholds()[mode] if hybrid_mode else None'),
        (' if mode in ("rd","rh") else []',' if mode in REPLAY else []'),
        ('        bound=0 if mode=="alert" else G+(100 if mode=="hybrid" else NORMAL_WIDTH)',
         '        bound=G+100'),
        ('        width=NORMAL_WIDTH','        width=WIDTHS.get(mode,NORMAL_WIDTH)'),
        ('        if mode=="hybrid":','        if hybrid_mode:'),
        ('trial>=320:', 'trial>=stop_targets:'),
        ('        if replay:\n            width=replay_by_t[t]', '        if mode in REPLAY:\n            width=replay_by_t[t]'),
        ('            if mode in ("p1000","demand","hybrid") and idx<5:',
         '            if adaptive and idx<5:'),
        ('        if mode in ("demand","hybrid"):\n            actions[t+1000]=(0,24)',
         '        if adaptive:\n            actions[t+1000]=(0,24)'),
        ('    display_metrics=metrics if mode not in ("rd","rh") else [',
         '    display_metrics=metrics if adaptive else ['),
        ('if w and mode not in ("rd","rh")','if w and adaptive'),
        ('    if mode in ("demand","hybrid"):\n        target=BATCH/"schedules"/f"{case.input}-{\'rd\' if mode==\'demand\' else \'rh\'}.json"',
         '    if adaptive:\n        target=BATCH/"schedules"/f"{case.input}-r{case.mode}.json"'),
        ('    summary=json_data(run/"audit.json")',
         '    summary=json_data(run/"audit.json")\n'
         '    meta=json_data(run/"run.json")\n'
         '    assert meta["probe_width_us"]==WIDTHS.get(mode,50)\n'
         '    assert meta["probe_stop_targets"]==(stop_targets if hybrid_mode else 320)'),
    ]
    for before, after in edits:
        text = checked_replace(text, before, after)
    (BATCH / "audit_control.py").write_text(text, newline="\n")

if __name__ == "__main__":
    main()
