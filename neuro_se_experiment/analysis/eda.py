"""Offline Neuro-SE pilot analysis. Run with --help for inputs and output options."""

import argparse
import html
import json
import shutil
import subprocess
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from PIL import Image
from scipy import signal

ROOT = Path(__file__).resolve().parents[1]
POINTS = ("Fp1", "Fz", "C3", "C4", "Pz", "Oz")


def events(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def read_eye(path):
    """Read unthinned GAZE samples, standard EFIX records and clock anchors."""
    samples, fixes, anchors = [], [], []
    eyes = []
    rate = np.nan
    bounds = None
    with path.open(encoding="ascii", errors="replace") as stream:
        for record in stream:
            fields = record.split()
            if not fields:
                continue
            if fields[:2] == ["SAMPLES", "GAZE"]:
                eyes = [eye for eye in ("LEFT", "RIGHT") if eye in fields]
                if "RATE" in fields:
                    rate = float(fields[fields.index("RATE") + 1])
            elif fields[0] == "END":
                eyes = []
            elif fields[:1] == ["MSG"] and fields[2:3] == ["NEURO_SE_UNIX"]:
                anchors.append((float(fields[1]), float(fields[3])))
            elif fields[:1] == ["MSG"] and fields[2:3] in (["GAZE_COORDS"], ["DISPLAY_COORDS"]):
                bounds = tuple(map(float, fields[3:7]))
            elif fields[0] == "EFIX" and len(fields) >= 8:
                fixes.append((fields[1], *map(float, fields[2:8])))
            elif eyes and fields[0][0].isdigit() and len(fields) >= 1 + 3 * len(eyes):
                values = [float(value) if value != "." else np.nan for value in fields[:1 + 3 * len(eyes)]]
                samples.append(values + [np.nan] * (7 - len(values)))
    gaze = pd.DataFrame(samples, columns=["tracker_ms", "x1", "y1", "pupil1", "x2", "y2", "pupil2"])
    fixation = pd.DataFrame(fixes, columns=["eye", "start_ms", "end_ms", "duration_ms", "x", "y", "pupil"])
    if not gaze.empty:
        for eye in (1, 2):
            cols = [f"{kind}{eye}" for kind in ("x", "y", "pupil")]
            gaze.loc[~np.isfinite(gaze[cols]).all(axis=1) | gaze[cols[-1]].le(0), cols] = np.nan
        for kind in ("x", "y", "pupil"):
            gaze[kind] = gaze[[kind + "1", kind + "2"]].mean(axis=1)
        gaze["t_tracker_s"] = (gaze.tracker_ms - gaze.tracker_ms.iloc[0]) / 1000
        if anchors:
            tracker, unix = anchors[-1]
            gaze["t_unix"] = unix + (gaze.tracker_ms - tracker) / 1000
            fixation["mid_unix"] = unix + ((fixation.start_ms + fixation.end_ms) / 2 - tracker) / 1000
    return gaze, fixation, rate, bounds, len(anchors)


def save(fig, path):
    fig.savefig(path, dpi=135, bbox_inches="tight")
    plt.close(fig)


def eeg_analysis(data, output, trials):
    props = json.loads((data / "properties.json").read_text())
    channels = props["channel_names"]
    rate = 1e6 / props["sampling_interval"]
    def read_rows():
        with (data / "datablocks.csv").open("rb") as stream:
            for row in stream:
                yield row.rstrip(b"\r\n;") + b"\n"
    raw = np.loadtxt(read_rows(), delimiter=",", ndmin=2)
    if raw.shape[1] != len(channels) + 2:
        raise ValueError(f"{data}: channel count does not match properties")
    block, unix = raw[:, 0].astype(int), raw[:, 1]
    values = raw[:, 2:]
    seams = np.flatnonzero(np.diff(block)) + 1
    lost = np.diff(block[np.r_[0, seams]])
    cut = seams[(lost != 1) | (np.diff(unix)[seams - 1] > 0.25)]
    segments = np.split(values, cut)
    longest = max(segments, key=len)
    f, psd = signal.welch(longest, fs=rate, nperseg=min(len(longest), round(rate * 4)), axis=0)
    psd = np.maximum(psd, np.finfo(float).tiny)
    filtered = signal.sosfiltfilt(signal.butter(4, [1, 40], fs=rate, btype="bandpass", output="sos"), longest, axis=0)
    rms = np.sqrt(np.mean(filtered ** 2, axis=0))
    metrics = pd.DataFrame({"channel": channels, "median_raw": np.median(values, axis=0),
                            "iqr_raw": np.diff(np.percentile(values, [25, 75], axis=0), axis=0)[0],
                            "rms_1_40_raw": rms})
    for name, lo, hi in (("theta", 4, 8), ("alpha", 8, 13), ("beta", 13, 30)):
        band = (f >= lo) & (f < hi)
        metrics[name + "_power_raw2"] = psd[band].sum(axis=0) * (f[1] - f[0])
    metrics.to_csv(output / "eeg_channels.csv", index=False)
    pd.DataFrame(psd, index=pd.Index(f, name="hz"), columns=channels).to_csv(output / "eeg_psd.csv")
    fig, ax = plt.subplots(2, 2, figsize=(13, 8), layout="constrained")
    idx = [channels.index(name) for name in POINTS if name in channels]
    count = min(len(longest), round(rate * 12))
    scale = np.maximum(np.percentile(np.abs(filtered[:count, idx]), 95, axis=0), 1)
    for k, col in enumerate(idx):
        ax[0, 0].plot(np.arange(count) / rate, filtered[:count, col] / scale[k] + k * 3, lw=.65)
    ax[0, 0].set(yticks=np.arange(len(idx)) * 3, yticklabels=[channels[i] for i in idx],
                 title="ЭЭГ 1–40 Гц, нормированные трассы", xlabel="Секунды от начала фрагмента")
    keep = (f >= 1) & (f <= 90)
    for col in idx:
        ax[0, 1].semilogy(f[keep], psd[keep, col], lw=.9, label=channels[col])
    ax[0, 1].axvline(50, ls=":", color="grey")
    ax[0, 1].legend(ncol=3, fontsize=8)
    ax[0, 1].set(title="Спектр Welch", xlabel="Гц", ylabel="Ед. RDA²/Гц")
    ax[1, 0].bar(np.arange(len(rms)), rms)
    ax[1, 0].set(xticks=np.arange(0, len(rms), 4), xticklabels=channels[::4], title="RMS по каналам после фильтра")
    dt = np.diff(unix[np.r_[0, seams]])
    ax[1, 1].plot(unix[seams] - unix[0], dt * 1000, lw=.65)
    for start in trials.start_unix.dropna():
        if unix[0] <= start <= unix[-1]:
            ax[1, 1].axvline(start - unix[0], color="purple", alpha=.2)
    ax[1, 1].set(title="Интервалы между блоками RDA", xlabel="Секунды по часам записи", ylabel="мс")
    save(fig, output / "eeg.png")
    return {"eeg_samples": len(raw), "eeg_channels": len(channels), "eeg_hz": rate,
            "eeg_duration_nominal_s": len(raw) / rate, "eeg_duration_write_s": unix[-1] - unix[0],
            "eeg_discontinuities": len(cut), "eeg_longest_segment_s": len(longest) / rate}


def trial_windows(path, behavior):
    trials = pd.read_csv(path).drop(columns=["keystroke_log", "final_input"], errors="ignore")
    ends = {e["task_id"]: e["t_unix"] for e in behavior if e["kind"] == "next_accepted"}
    trials["end_unix"] = trials.task_id.map(ends)
    trials["start_unix"] = trials.end_unix - trials.total_duration_sec
    trials["all_correct"] = trials.false_alarm_count.eq(0) & trials.miss_count.eq(0)
    return trials


def gaze_overview(gaze, bounds, output):
    t = gaze.t_tracker_s
    fig, axes = plt.subplots(3, 1, figsize=(12, 7), sharex=True, layout="constrained")
    for axis, key, label in zip(axes, ("x", "y", "pupil"), ("X, px", "Y, px", "Зрачок, ед. EyeLink")):
        axis.plot(t.iloc[::5], gaze[key].iloc[::5], lw=.65, color="#175a81")
        axis.set_ylabel(label)
    axes[0].set_title("Взгляд и зрачок по времени трекера")
    axes[-1].set_xlabel("Секунды от первого отсчёта")
    save(fig, output / "gaze_time.png")
    fig, ax = plt.subplots(figsize=(9, 5), layout="constrained")
    x0, y0, x1, y1 = bounds
    visible = gaze.x.between(x0, x1) & gaze.y.between(y0, y1)
    if visible.any():
        ax.hexbin(gaze.x[visible], gaze.y[visible], gridsize=55, extent=(x0, x1, y0, y1),
                  bins="log", mincnt=1, cmap="magma")
    ax.set(xlim=(x0, x1), ylim=(y1, y0), aspect="equal", title="Плотность взгляда за сессию",
           xlabel="X, px", ylabel="Y, px")
    save(fig, output / "gaze_density.png")
    return visible


def stimulus_box(window, image):
    w, h = window["points"]
    ox, oy = window["origin_pt"]
    scale = min((w - .08 * h) / image.width, .64 * h / image.height)
    iw, ih = image.width * scale, image.height * scale
    return ox + w / 2 - iw / 2, oy + .42 * h - ih / 2, iw, ih


def overlays(gaze, fixes, trials, behavior, tasks, output, bounds, fit_images):
    rows = []
    geometry = [e for e in behavior if e["kind"] == "display_geometry"]
    if "t_unix" not in gaze or not geometry or not fit_images:
        return rows
    for trial in trials.itertuples():
        task = tasks.get(trial.task_id)
        if not task or trial.stimulus_type != "image" or trial.line_style != "mono":
            continue
        previous = [e["window"] for e in geometry if e["t_unix"] <= trial.start_unix]
        changed = any(trial.start_unix < e["t_unix"] < trial.end_unix for e in geometry)
        if not previous or changed or any(e.get("task_id") == trial.task_id and e["kind"] == "code_layout"
                                         for e in behavior):
            continue
        window = previous[-1]
        if window.get("scale") != 1 or tuple(bounds) != (0, 0, window["screen"][0] - 1, window["screen"][1] - 1):
            continue
        path = ROOT / task["image_path"]
        if not path.is_file():
            continue
        with Image.open(path) as source:
            image = source.convert("RGB")
        x, y, w, h = stimulus_box(window, image)
        observed = gaze[gaze.t_unix.ge(trial.start_unix) & gaze.t_unix.lt(trial.end_unix)]
        valid = observed.dropna(subset=["x", "y"])
        on_image = valid[valid.x.between(x, x + w) & valid.y.between(y, y + h)]
        target = fixes[(fixes.eye == "L") & fixes.mid_unix.ge(trial.start_unix)
                       & fixes.mid_unix.lt(trial.end_unix)].sort_values("mid_unix")
        target = target[target.x.between(x, x + w) & target.y.between(y, y + h)]
        if valid.empty:
            continue
        ox, oy = window["origin_pt"]
        ww, wh = window["points"]
        def count_in(box):
            left, top, width, height = box
            return int((valid.x.between(left, left + width) & valid.y.between(top, top + height)).sum())

        margin = .04 * wh
        button = min(.56 * wh, (ww - 2 * margin) * .43)
        answer_count = count_in((ox + margin, oy + .865 * wh, ww - 2 * margin - button - .03 * wh, .11 * wh))
        next_count = count_in((ox + ww - margin - button, oy + .865 * wh, button, .11 * wh))
        filename = f"{trial.task_id}.png"
        fig, ax = plt.subplots(figsize=(10, 5), layout="constrained")
        ax.imshow(image, extent=(x, x + w, y + h, y))
        thin = on_image.iloc[::max(1, len(on_image) // 1800)]
        ax.scatter(thin.x, thin.y, s=6, c="#48ddff", alpha=.22, label="Отсчёты")
        ax.scatter(target.x, target.y, s=(target.duration_ms * .24).clip(28, 240),
                   c="#ffca54", edgecolors="#4f3100", alpha=.8, label="Фиксации EyeLink (L)")
        for i, point in enumerate(target.itertuples(), 1):
            ax.annotate(str(i), (point.x, point.y), xytext=(5, -5), textcoords="offset points",
                        fontsize=7, color="white")
        ax.set(xlim=(x, x + w), ylim=(y + h, y), xlabel="X экрана, px", ylabel="Y экрана, px",
               title=f"{trial.task_id} · {len(on_image) / len(valid):.0%} валидных отсчётов на стимуле")
        ax.legend(loc="upper right", fontsize=8)
        save(fig, output / filename)
        rows.append({"task_id": trial.task_id, "valid_samples": len(valid), "samples_in_image_aoi": len(on_image),
                     "image_fraction_valid": len(on_image) / len(valid), "left_fixations_in_image": len(target),
                     "samples_in_answer_aoi": answer_count, "samples_in_next_aoi": next_count,
                     "aoi_x": x, "aoi_y": y, "aoi_w": w, "aoi_h": h,
                     "trial_duration_s": trial.total_duration_sec, "figure": filename})
    return rows


def behavior_plot(trials, output):
    fig, axes = plt.subplots(2, 1, figsize=(12, 8), layout="constrained")
    grid = trials.pivot(index="session_id", columns="task_id", values="total_duration_sec")
    image = axes[0].imshow(np.log10(grid), cmap="viridis", aspect="auto")
    axes[0].set(yticks=range(len(grid)), yticklabels=[s[-6:] for s in grid.index],
                xticks=range(len(grid.columns)), xticklabels=range(1, len(grid.columns) + 1),
                title="Время на задание, секунды (цвет в логарифмической шкале)", xlabel="Задание")
    fig.colorbar(image, ax=axes[0], label="log₁₀(секунды)")
    for r in range(len(grid)):
        for c in range(len(grid.columns)):
            axes[0].text(c, r, f"{grid.iloc[r,c]:.2f}", ha="center", va="center", fontsize=8, color="white")
    score = trials.groupby("session_id")[["hit_count", "false_alarm_count", "miss_count"]].sum()
    score.columns = ["Попадания", "Ложные отметки", "Пропуски"]
    score.plot.bar(ax=axes[1], color=["#2a9d8f", "#e76f51", "#457b9d"], rot=0)
    axes[1].set(xlabel="Сессия", ylabel="Количество строк", title="Ответы по сессиям")
    save(fig, output / "behavior.png")


def report(output, inventory, summaries, trials, aoi):
    def table(frame):
        return frame.round(3).to_html(index=False, border=0, na_rep="—")

    def figure(path, caption):
        return f'<figure><a href="{path}"><img loading="lazy" src="{path}"></a><figcaption>{caption}</figcaption></figure>'

    parts = ["""<!doctype html><html lang="ru"><meta charset="utf-8"><title>Neuro-SE · пилотный EDA</title>
<style>body{font:16px/1.55 system-ui;max-width:1180px;margin:2.5rem auto;padding:0 1.4rem;color:#17233b}
table{border-collapse:collapse;font-size:.86rem}td,th{padding:.35rem .6rem;border-bottom:1px solid #dfe5ec}
.scroll{overflow:auto}figure{margin:1rem 0}img{max-width:100%;display:block}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(360px,1fr));gap:1rem}
figcaption{color:#485872}details{margin:.65rem 0}</style>
<h1>Neuro-SE · пилотный EDA</h1>
<p>ЭЭГ, ответы и координаты EyeLink из записей стенда. Сессии с заглушками оставлены в инвентаризации.
Сессии могут относиться к одному участнику. Описательная статистика показана по сессиям и заданиям.</p>
<nav><a href="inventory.csv">Инвентаризация CSV</a> · <a href="sessions.csv">Качество сессий CSV</a> ·
<a href="trials.csv">Задания CSV</a> · <a href="aoi.csv">Области интереса CSV</a></nav>
<h2>Качество записей</h2>""", '<div class="scroll">' + table(summaries) + '</div>']
    if not trials.empty:
        parts.append(figure("behavior.png", "Время и ответы по всем записанным попыткам на стенде."))
        short = int(trials.total_duration_sec.lt(.5).sum())
        parts.append(f"<p>{short} из {len(trials)} попыток завершились быстрее 0,5 с. "
                     "Порог используется для диагностики и не удаляет наблюдения.</p>")
    parts.append("""<h2>Как читать графики</h2><ul>
<li>Время начала задания восстановлено как время принятия ответа минус длительность из trials.csv.
Метка NEURO_SE_UNIX связывает часы EyeLink и ПК. Один якорь даёт смещение, дрейф часов остаётся неизвестным.</li>
<li>ЭЭГ использует частоту из RDA, а времена записи строк служат для диагностики пакетной доставки.
Спектр рассчитан на самом длинном непрерывном фрагменте. Нулефазный фильтр 1–40 Гц применяется к трассам и RMS.
Амплитуды указаны в единицах RDA. Автоматическое удаление артефактов и физиологическая интерпретация не применялись.</li>
<li>Валидные координаты двух глаз усредняются, при пропуске используется доступный глаз.
Пронумерованные окружности — события EFIX левого глаза, отсортированные по времени.
Доля внутри изображения — доля валидных отсчётов внутри его прямоугольника.
CSV областей интереса содержит также количества отсчётов в поле ответа и на кнопке перехода.</li>
<li>Фон наложения восстановлен из PNG стимула и геометрии PsychoPy. Это приближение, а не сохранённый кадр.
Наложения ограничены заданиями с PNG, стабильной геометрией и явной привязкой часов. AOI соответствует всему PNG.</li></ul>""")
    for session in summaries.itertuples():
        sid = session.session_id
        parts.append(f'<h2>Сессия {sid}</h2><div class="grid">')
        for filename, caption in (("eeg.png", "ЭЭГ и интервалы доставки"), ("gaze_time.png", "Взгляд и зрачок"),
                                  ("gaze_density.png", "Плотность по экрану")):
            if (output / sid / filename).exists():
                parts.append(figure(f"{sid}/{filename}", caption))
        parts.append("</div>")
        if not aoi.empty:
            selected = aoi[aoi.session_id.eq(sid)]
            if not selected.empty:
                parts.append('<details open><summary>Наложения взгляда и области интереса</summary><div class="grid">')
                for row in selected.itertuples():
                    parts.append(figure(f"{sid}/{row.figure}",
                                        f"{html.escape(row.task_id)} · {row.image_fraction_valid:.0%} внутри PNG"))
                parts.append("</div></details>")
    parts.append('<details><summary>Инвентаризация исходных папок</summary>' + table(inventory) + "</details></html>")
    (output / "index.html").write_text("\n".join(parts), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--studies", type=Path, default=ROOT / "data/studies")
    parser.add_argument("--output", type=Path, default=Path(__file__).parent / "output")
    parser.add_argument("--edf2asc", default=shutil.which("edf2asc"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    tasks = {item["task_id"]: item for item in json.loads((ROOT / "assets/tasks.json").read_text())}
    global_log = args.studies.parent / "experiment.log"
    log = global_log.read_text(encoding="utf-8", errors="replace") if global_log.exists() else ""
    manifest_dirs = list(args.studies.glob("*/sessions/*"))
    inventory, summaries, all_trials, all_aoi = [], [], [], []
    for path in sorted(manifest_dirs, key=lambda p: p.name):
        sid = path.name
        edf = next(iter(sorted((path / "gaze").glob("*.edf"))), None)
        behavior_file = path / "behavior/interactions.jsonl"
        trial_file = path / "trials.csv"
        eeg_file = path / "eeg/datablocks.csv"
        inventory.append({"session_id": sid, "study_id": path.parent.parent.name, "edf": edf is not None,
                          "eeg_csv": eeg_file.exists(), "trials_csv": trial_file.exists()})
        if not edf or not trial_file.exists() or not behavior_file.exists():
            continue
        print(f"Analyzing {sid}", flush=True)
        out = args.output / sid
        out.mkdir(exist_ok=True)
        behavior = events(behavior_file)
        trials = trial_windows(trial_file, behavior)
        all_trials.append(trials)
        info = {"session_id": sid, "trials": len(trials), "median_trial_s": trials.total_duration_sec.median(),
                "trials_below_0_5s": int(trials.total_duration_sec.lt(.5).sum()),
                "all_correct": int(trials.all_correct.sum())}
        if eeg_file.exists():
            info.update(eeg_analysis(path / "eeg", out, trials))
        event_path = path / "gaze/gaze_events.csv"
        if event_path.exists():
            event_frame = pd.read_csv(event_path)
            info["unique_blink_start_events"] = int(event_frame.drop_duplicates().event.eq("blink_start").sum())
        asc = edf.with_suffix(".asc")
        if not asc.exists() and not args.edf2asc:
            summaries.append({**info, "gaze_status": "требуется EDF2ASC"})
            continue
        with TemporaryDirectory(prefix="neuro-eda-") as directory:
            if not asc.exists():
                result = subprocess.run([args.edf2asc, "-ftime", "-p", directory, str(edf.resolve())],
                                        capture_output=True, timeout=120)
                asc = Path(directory) / edf.with_suffix(".asc").name
                if not asc.is_file() or (result.returncode and b"Converted successfully:" not in result.stdout):
                    summaries.append({**info, "gaze_status": f"ошибка EDF2ASC ({result.returncode})"})
                    continue
            gaze, fixes, rate, bounds, anchors = read_eye(asc)
        if gaze.empty or bounds is None:
            summaries.append({**info, "gaze_status": "нет отсчётов или границ экрана"})
            continue
        visible = gaze_overview(gaze, bounds, out)
        export = gaze[["tracker_ms", "t_tracker_s", "x", "y", "pupil"]
                      + (["t_unix"] if anchors else [])].assign(on_screen=visible)
        export.to_csv(out / "gaze_clean.csv.gz", index=False)
        fixes.to_csv(out / "fixations.csv", index=False)
        valid = int(gaze.x.notna().sum())
        info.update(gaze_status="синхронизирован" if anchors else "часы трекера",
                    gaze_hz=rate, gaze_samples=len(gaze), gaze_valid_pct=valid / len(gaze) * 100,
                    gaze_on_screen_pct=visible.sum() / len(gaze) * 100,
                    gaze_clock_anchors=anchors, left_fixations=int(fixes.eye.eq("L").sum()))
        section = log.partition(f"BEGIN session id={sid} ")[2].split("END session", 1)[0]
        fit_images = "mode=fit" in section and "mode=scroll" not in section and "Code layout=scroll" not in section and "Task layout=sidebar" not in section
        aois = overlays(gaze, fixes, trials, behavior, tasks, out, bounds, fit_images)
        info["image_overlays"] = len(aois)
        all_aoi.extend({"session_id": sid, **row} for row in aois)
        summaries.append(info)
    inventory = pd.DataFrame(inventory)
    summaries = pd.DataFrame(summaries)
    trials = pd.concat(all_trials, ignore_index=True) if all_trials else pd.DataFrame()
    aoi = pd.DataFrame(all_aoi)
    for name, table in (("inventory", inventory), ("sessions", summaries), ("trials", trials), ("aoi", aoi)):
        table.to_csv(args.output / f"{name}.csv", index=False)
    if not trials.empty:
        behavior_plot(trials, args.output)
    report(args.output, inventory, summaries, trials, aoi)
    print(f"Report: {args.output / 'index.html'}")


if __name__ == "__main__":
    main()
