"""Rebuild the embedded EyeLink replay without recomputing spectra."""
import json
import subprocess
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
START = "<!-- replay:start -->"
END = "<!-- replay:end -->"
PILOT_20261218_ASSET = "19c582c8dffc03cf24b684bb4d6fc492d1394e4a:neuro_se_experiment/assets/pilot_tasks.json"


def load_recorded_pilot_tasks():
    """Load the stimulus revision used in the December 18 recording."""
    encoded = subprocess.check_output(
        ["git", "show", PILOT_20261218_ASSET], cwd=HERE.parent
    )
    return {task["task_id"]: task for task in json.loads(encoded)}



def replay(out):
    trials = pd.read_csv(out / "trials.csv")
    fixes = pd.read_csv(out / "fixations.csv").sort_values("mid_unix")
    samples = pd.read_csv(out / "gaze_clean.csv.gz")
    tasks = load_recorded_pilot_tasks()
    frames, records = [], []
    for trial in trials.itertuples():
        task = tasks[trial.task_id]
        assert set(task["bug_lines"]) == set(json.loads(trial.bug_lines))
        start, end = trial.onset, trial.end_unix
        lo, hi = samples.t_unix.searchsorted([start, end])
        gaze = samples.iloc[lo:hi:80]
        points = []
        for point in gaze.itertuples():
            t = round((point.t_unix - start)*1000)
            points.append([t, round(point.x), round(point.y), round(point.pupil)]
                          if point.on_screen else [t])
        seq = []
        for f in fixes[(fixes.mid_unix >= start) & (fixes.mid_unix < end)].itertuples():
            if not (0 <= f.x <= 1919 and 0 <= f.y <= 1079):
                continue
            mid = (f.mid_unix - start)*1000
            half = (f.end_ms - f.start_ms)/2
            begin = max(0, round(mid-half))
            stop = min(round((end-start)*1000), round(mid+half))
            seq.append([begin, stop, f.x, f.y])
            records.append(dict(task_id=trial.task_id, order=len(seq), start_ms=begin,
                                end_ms=stop, x=f.x, y=f.y, pupil=f.pupil))
        frames.append(dict(id=trial.task_id, code=task["code_text"].expandtabs(4).splitlines(),
                           label=trial.label_text, duration=round((end-start)*1000),
                           visible=round(trial.visible*100,1), fixes=seq, gaze=points,
                           answer=json.loads(trial.reported_lines), key=task["bug_lines"]))
    counts = pd.read_csv(out / "aoi.csv").set_index("task_id")
    assert all(len(t["fixes"]) == counts.loc[t["id"], "visible_fixations"] for t in frames)
    pd.DataFrame(records).to_csv(out / "scanpaths.csv", index=False)
    data = json.dumps(frames, ensure_ascii=False, allow_nan=False, separators=(",",":"))
    template = (HERE / "replay.html").read_text(encoding="utf-8")
    return START + template.replace("/*DATA*/",data.replace("<",r"\u003c")) + END


def refresh(out):
    path = out / "index.html"
    html = path.read_text(encoding="utf-8")
    if START in html:
        html = html.split(START)[0] + html.split(END)[1]
    html = html.replace("<header>", replay(out)+"<header>", 1)
    html = html.replace("<details><summary>S","<details open><summary>S")
    html = html.replace("Откройте нужное задание.", "Все задания показаны в порядке предъявления.")
    path.write_text(html, encoding="utf-8")


if __name__ == "__main__":
    refresh(HERE / "output/pilot_20261218")
