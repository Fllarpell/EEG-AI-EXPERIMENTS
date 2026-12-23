"""Offline analysis for the 18 December session. Run from neuro_se_experiment."""

# %% Подготовка данных
import json
import re
import os
import base64
from pathlib import Path
import numpy as np
import pandas as pd
from scipy import signal
import sys

# При открытии сохранённого ноутбука ядро может стартовать в каталоге отчёта.
if "__file__" not in globals():
    here = Path.cwd()
    folder = next(
        d
        for parent in (here, *here.parents)
        for d in (parent, parent / "analysis", parent / "neuro_se_experiment/analysis")
        if (d / "pilot.py").is_file() and (d / "eda.py").is_file()
    )
    sys.path.insert(0, str(folder))
from eda import ROOT, events, trial_windows, read_eye, plt, save

src = ROOT / "data/studies/exp_20261218_131213/sessions/20261218_131214"
out = ROOT / "analysis/output/pilot_20261218"
out.mkdir(parents=True, exist_ok=True)
parts = []
ref = "https://github.com/Mardal/fnirs_motorcortex/blob/maksim-bat/ReadyDataAnalysis.ipynb"


def section(title, note, frame=None):
    parts.append(f"<h2>{title}</h2><p>{note}</p>")
    if frame is not None:
        parts.append("<div>" + frame.round(3).to_html(index=False, border=0) + "</div>")


def plot(fig, name):
    path = out / (name + ".png")
    save(fig, path)
    embed(name)


def embed(name):
    path = out / (name + ".png")
    parts.append(
        '<img alt="'
        + name
        + '" src="data:image/png;base64,'
        + base64.b64encode(path.read_bytes()).decode()
        + '">'
    )


def export(df, name):
    df.to_csv(out / (name + ".csv"), index=False)


def db(x):
    return 10 * np.log10(np.maximum(x, 1e-20))


log = events(src / "behavior/interactions.jsonl")
tr = trial_windows(src / "trials.csv", log)
assert tr.task_id.is_unique and tr.task_id.iloc[0] == "S10"
starts = {e["task_id"]: e["t_unix"] for e in log if e["kind"] == "code_page"}
tr["onset"] = tr.task_id.map(starts)
tr["delta_s"] = tr.onset - tr.start_unix
assert (
    tr.delta_s.abs().max() < 1
    and (tr.onset.iloc[1:].values > tr.end_unix.values[:-1]).all()
)
tr["badge"] = tr.label_text.map(
    {"Сгенерировано ИИ": "ИИ", "Написано человеком": "Человек"}
)
assert tr.badge.notna().all()
tr["first_edit_s"] = [
    min(
        (
            e["t_unix"] - r.onset
            for e in log
            if e.get("task_id") == r.task_id and e["kind"] == "text_change"
        ),
        default=np.nan,
    )
    for r in tr.itertuples()
]
tr["role"] = ["вводное"] + ["основное"] * (len(tr) - 1)
answers = json.loads(next(src.parents[1].glob("answers_*.json")).read_text())["answers"]
filled = sum(
    any(a.get(k) not in ("", None) for k in ("answer_value", "choice_text"))
    for a in answers
)
main = tr.iloc[1:]
tp, fp, fn = main[["hit_count", "false_alarm_count", "miss_count"]].sum()
section(
    "01 / Поиск ошибок",
    f"Один участник · {len(tr)} заданий. S10 показано первым в обычном режиме. "
    f"Далее сводки по {len(main)} остальным. Заполнено полей анкеты {filled}/{len(answers)}. "
    f"Медиана времени {main.total_duration_sec.median():.1f} с. Полностью верных ответов {main.all_correct.sum()}. "
    f"Найдено {tp} из {tp+fn} строк с ошибками, лишних отметок {fp}. "
    f"Точность отметок {tp/(tp+fp):.1%}, полнота {tp/(tp+fn):.1%}. "
    "Сверка с ключом trials.csv. Пустой ответ и задание без ошибок различаются. "
    "first_edit_s — задержка до первого изменения ввода.",
    tr[
        [
            "task_id",
            "badge",
            "difficulty",
            "bug_lines",
            "reported_lines",
            "hit_count",
            "false_alarm_count",
            "miss_count",
            "total_duration_sec",
            "first_edit_s",
        ]
    ],
)
fig, ax = plt.subplots(2, 1, figsize=(12, 5), sharex=True)
colors = np.where(tr.badge == "ИИ", "#00857c", "#6350a8")
ax[0].bar(tr.task_id, tr.total_duration_sec, color=colors)
ax[0].scatter(tr.task_id, tr.first_edit_s, c="black", s=20, label="Первое изменение")
ax[0].set_ylabel("Время, с")
ax[0].legend()
ax[1].bar(tr.task_id, tr.hit_count, label="Попадания", color="#00857c")
ax[1].bar(
    tr.task_id,
    tr.false_alarm_count,
    bottom=tr.hit_count,
    label="Лишние",
    color="#ec9847",
)
ax[1].bar(tr.task_id, -tr.miss_count, label="Пропуски", color="#b53354")
ax[1].legend(ncol=3, loc="lower right")
ax[0].set_title("Бирюзовый — ИИ, фиолетовый — человек. Первое задание вводное")
plot(fig, "behavior")

# %% Временная шкала и каналы
props = json.loads((src / "eeg/properties.json").read_text())
names = np.array(props["channel_names"])
fs = int(1e6 / props["sampling_interval"])
assert fs == 1000
with (src / "eeg/datablocks.csv").open("rb") as stream:
    raw = np.loadtxt((line.rstrip(b"\r\n;") for line in stream), delimiter=",")
assert raw.shape[1] == len(names) + 2 and np.isfinite(raw).all()
idx = np.r_[0, np.flatnonzero(np.diff(raw[:, 0])) + 1]
blocks = raw[idx, 0].astype(int)
wall = raw[idx, 1]
assert np.all(np.diff(blocks) == 1) and np.all(np.diff(wall) > 0)
assert np.all(np.diff(np.r_[idx, len(raw)]) == 20)
markers = (src / "eeg/markers.csv").read_text()
loss = re.findall(r"^(\d+),.*LostSamples:\s*(\d+)", markers, re.M)
drift = wall - wall[0] - idx / fs
export(pd.DataFrame(dict(block=blocks, unix=wall, delta_s=drift)), "clock")
section(
    "02 / Синхронизация",
    f"{len(raw):,} отсчётов × {len(names)} столбца · {fs} Гц. "
    f"{len(idx)} последовательных блоков по 20 строк. Между первым и последним блоками по часам ПК "
    f"{wall[-1]-wall[0]:.2f} с, по частоте {idx[-1]/fs:.2f} с. Расхождение {drift[-1]:.2f} с. "
    f"Маркеров LostSamples {len(loss)}, сумма {sum(int(n) for _,n in loss)} отсчётов. "
    "Это не объясняет расхождение. Частоты считаются на сетке прибора. Привязка к заданиям приблизительна по времени записи блока. "
    f"Начало code_page и конец минус длительность расходятся максимум на {tr.delta_s.abs().max()*1000:.1f} мс. "
    "Для ERP нужна независимая проверка задержек.",
)
fig, ax = plt.subplots(1, 2, figsize=(12, 3))
ax[0].plot(idx / fs, drift)
ax[0].set(xlabel="Секунды по ЭЭГ", ylabel="ПК − ЭЭГ, с")
ax[1].hist(np.diff(wall) * 1000, 80)
ax[1].set(xlabel="Между записями блоков, мс", ylabel="Число блоков")
plot(fig, "clock")

# %% Спектры и контроль качества
width = 2 * fs
n = len(raw) // width
x = raw[: n * width, 2:].reshape(n, width, len(names))
offset = np.median(raw[::100, 2:], axis=0)
candidate = abs(offset) < 5e6
spectra = []
for k in range(0, n, 16):
    f, p = signal.periodogram(
        x[k : k + 16], fs, window="hann", axis=1, detrend="linear"
    )
    spectra.append(p[:, :161].astype("float32"))
ps = np.concatenate(spectra)
f = f[: ps.shape[1]]


def power(lo, hi):
    return ps[:, (f >= lo) & (f < hi)].sum(axis=1) * 0.5


rms = np.sqrt(power(1, 40))
typical = np.median(rms, axis=0)
ratio = typical / np.median(typical[candidate])
keep = candidate & (ratio >= 0.2) & (ratio <= 5)
line = db(power(49, 51) * 2 / (power(46, 48) + power(52, 54) + 1e-16))
qc = pd.DataFrame(
    dict(
        channel=names,
        offset=offset,
        rms=typical,
        ratio=ratio,
        line_dB=np.median(line, axis=0),
        keep=keep,
    )
)
export(qc, "channels")
section(
    "03 / Какие каналы оставить",
    f"По описанию использовали 32 датчика. У {(~candidate).sum()} столбцов "
    "модуль медианы каждого сотого отсчёта выше 5 млн. Статус подключений следует сверить с монтажом. "
    f'Из {candidate.sum()} оставшихся исключены {", ".join(names[candidate & ~keep])} '
    "по отношению типичной амплитуды к медиане группы вне 0,2–5. "
    f"В сводке {keep.sum()} каналов. Пороги выбраны по этой записи. Единицы исходного RDA, без пересчёта в мкВ. "
    "RMS — корень из мощности 1–40 Гц. line_dB сравнивает 49–51 Гц со средним двух полос 46–48 и 52–54 Гц.",
)
fig, ax = plt.subplots(2, 1, figsize=(14, 5), sharex=True)
ax[0].bar(names, offset / 1e6, color=np.where(keep, "teal", "coral"))
ax[0].set_ylabel("Смещение, млн")
ax[1].bar(names, ratio, color=np.where(keep, "teal", "coral"))
ax[1].set_yscale("log")
ax[1].set_ylabel("Отношение RMS")
ax[1].tick_params(axis="x", labelrotation=90)
plot(fig, "sensors")
parts.append(
    "<details><summary>Все каналы и пороги</summary>"
    + qc.round(2).to_html(index=False)
    + "</details>"
)
t0 = wall[: n * 100 : 100]
t1 = wall[99 : n * 100 : 100]
tm = (t0 + t1) / 2
lost = np.isin(blocks[: n * 100].reshape(n, 100), [int(b) for b, _ in loss]).any(1)
relative = rms[:, keep] / typical[keep]
bad = (relative > 3) | (relative < 0.2)
ok = (~lost) & (bad.mean(1) <= 0.1)
section(
    "04 / Устойчивость сигнала",
    f"Неперекрывающиеся окна 2 с, Hann, удаление линейного тренда, шаг 0,5 Гц. "
    f"Остаток {len(raw)-n*width} отсчётов отброшен. Канал помечен при RMS вне 0,2–3 собственных медиан. "
    f"Без LostSamples и с ≤10% пометок осталось {ok.sum()}/{n} окон. "
    f"При верхней границе 2 и 5 медиан осталось соответственно "
    + " и ".join(
        str(((~lost) & (((relative > k) | (relative < 0.2)).mean(1) <= 0.1)).sum())
        for k in [2, 5]
    )
    + ". На карте белые участки соответствуют медиане, красные — всплескам.",
)
fig, ax = plt.subplots(figsize=(13, 6))
im = ax.imshow(
    np.log2(relative.T.clip(0.01)), aspect="auto", cmap="RdBu_r", vmin=-2, vmax=2
)
ax.set_yticks(range(keep.sum()), names[keep])
ax.set_xticks(np.searchsorted(tm, tr.onset), tr.task_id)
fig.colorbar(im, ax=ax, label="log₂ RMS / медиана")
plot(fig, "artifacts")
fig, ax = plt.subplots(2, 1, figsize=(12, 6))
j = np.flatnonzero(names == "Pz")[0]
segment = raw[fs * 10 : fs * 20, j + 2]
clean = signal.sosfiltfilt(
    signal.butter(4, [1, 40], fs=fs, btype="bandpass", output="sos"), segment
)
ax[0].plot(
    np.arange(len(segment)) / fs, segment - np.median(segment), label="Pz, без медианы"
)
ax[0].plot(np.arange(len(segment)) / fs, clean, label="1–40 Гц, иллюстрация")
ax[0].legend()
ax[0].set_xlabel("Секунды с начала фрагмента")
medps = np.median(ps[ok][:, :, keep], axis=0)
ax[1].plot(f, db(medps), alpha=0.32, lw=0.7)
ax[1].plot(f, db(np.median(medps, axis=1)), c="black")
ax[1].set(xlabel="Гц", ylabel="PSD, дБ относительно 1 ед²/Гц", xlim=(1, 70))
export(pd.DataFrame(medps, columns=names[keep]).assign(hz=f), "psd")
plot(fig, "spectrum")

# %% Эпохи и совместная динамика
bands = {"theta": (4, 8), "alpha": (8, 13), "beta": (13, 30)}
band = {key: power(*limits)[:, keep] for key, limits in bands.items()}
w = pd.DataFrame(dict(start=t0, end=t1, ok=ok, loss=lost, flag_share=bad.mean(1)))
for key, val in band.items():
    w[key] = np.median(db(val), axis=1)
w["task"] = ""
epochs = []
for i, r in tr.iterrows():
    inside = (t0 >= r.onset) & (t1 < r.end_unix)
    mask = inside & ok
    nominal = (
        (wall[0] + np.arange(n) * 2 >= r.onset)
        & (wall[0] + np.arange(n) * 2 + 2 <= r.end_unix)
        & ok
    )
    w.loc[inside, "task"] = r.task_id
    tr.loc[i, "windows"] = inside.sum()
    tr.loc[i, "retained"] = mask.sum()
    tr.loc[i, "same_windows"] = (mask & nominal).sum() / max(1, mask.sum())
    for key in bands:
        tr.loc[i, key] = w.loc[mask, key].median()
        tr.loc[i, key + "_nominal"] = w.loc[nominal, key].median()
    for part, ids in enumerate(np.array_split(np.flatnonzero(inside), 10)):
        valid = ids[ok[ids]]
        epochs.append(
            dict(
                task=r.task_id,
                part=part + 1,
                n=len(valid),
                **w.iloc[valid][list(bands)].median().to_dict(),
            )
        )
export(w, "windows")
ep = pd.DataFrame(epochs)
export(ep, "epochs")
section(
    "05 / Динамика по заданиям",
    "Медиана мощности по каналам в дБ, затем по полным окнам внутри задания. "
    "Тета 4–8, альфа 8–13, бета 13–30 Гц, правая граница исключена. "
    "Сверху медианный спектр по каналам, снизу отклонение альфа-мощности от медианы задания по десятым долям времени. "
    "Пустые клетки означают отсутствие пригодных окон. same_windows показывает долю окон, которые остались бы в той же задаче "
    "при отсчёте времени от первого блока строго по 1000 Гц.",
    tr[
        [
            "task_id",
            "windows",
            "retained",
            "same_windows",
            "theta",
            "alpha",
            "beta",
            "alpha_nominal",
        ]
    ],
)
fig, ax = plt.subplots(2, 1, figsize=(12, 6))
tf = db(np.median(ps[:, 2:81, keep], axis=2)).T
tf[:, ~ok] = np.nan
im = ax[0].imshow(
    tf,
    origin="lower",
    aspect="auto",
    extent=[0, n, 0.75, 40.25],
    vmin=np.nanpercentile(tf, 5),
    vmax=np.nanpercentile(tf, 95),
)
ax[0].set_xticks(np.searchsorted(tm, tr.onset), tr.task_id)
ax[0].set_ylabel("Гц")
fig.colorbar(im, ax=ax[0], label="дБ/Гц")
a = ep.alpha.values.reshape(len(tr), 10)
im = ax[1].imshow(
    a - np.nanmedian(a, axis=1)[:, None], aspect="auto", cmap="RdBu_r", vmin=-4, vmax=4
)
ax[1].set_yticks(range(len(tr)), tr.task_id)
ax[1].set_xticks(range(10), range(1, 11))
ax[1].set_xlabel("Десятая часть задания")
fig.colorbar(im, ax=ax[1], label="Δ дБ")
plot(fig, "epochs")
main_windows = ok & w.task.isin(tr.task_id.iloc[1:]).values
corr = pd.DataFrame(db(band["alpha"][main_windows]), columns=names[keep]).corr(
    method="spearman"
)
export(corr.reset_index(), "alpha_correlation")
section(
    "06 / Каналы и общие колебания",
    "Ранговая корреляция мощности альфа по оставшимся окнам основных заданий. "
    "Общий референс, движения и дрейф могут синхронно менять мощность. По карте нельзя установить связь между областями мозга.",
)
fig, ax = plt.subplots(figsize=(8, 7))
im = ax.imshow(corr, cmap="RdBu_r", vmin=-1, vmax=1)
ax.set_xticks(range(len(corr)), corr.columns, rotation=90)
ax.set_yticks(range(len(corr)), corr.columns)
fig.colorbar(im, ax=ax, label="ρ Спирмена")
plot(fig, "correlation")
del raw, x, ps

# %% Обзор записи по методике 12 декабря
from eda import eeg_analysis, behavior_plot

section(
    "06а / Трассы и спектр Welch",
    "Повторный расчёт по методике 12 декабря до отсева каналов. Спектр Welch по четырёхсекундным сегментам и RMS после фильтра 1–40 Гц. Непрерывность здесь определяется по номерам и времени блоков. В расчёте выше отдельно учтены метки LostSamples.",
)
eeg_info = eeg_analysis(src / "eeg", out, tr)
embed("eeg")
section(
    "06б / Время и ответы",
    "Включены все 13 предъявлений в порядке показа, включая вводное. Верхняя шкала обозначает порядковый номер. Нижняя диаграмма суммирует ответы по всей сессии.",
)
overview = out / "overview"
overview.mkdir(exist_ok=True)
behavior_plot(
    tr.assign(session_id=tr.session_id.astype(str), task_id=np.arange(1, len(tr) + 1)),
    overview,
)
embed("overview/behavior")
export(
    pd.DataFrame(
        [
            dict(file=str(p.relative_to(src)), bytes=p.stat().st_size)
            for p in sorted(src.rglob("*"))
            if p.is_file()
        ]
    ),
    "inventory",
)
# %% EyeLink
asc = Path(os.environ.get("PILOT_ASC", out.parent / "private/131214.asc"))
g, fix, rate, bounds, anchors = read_eye(asc)
assert bounds == (0, 0, 1919, 1079) and anchors == 1 and rate == 2000
assert g.tracker_ms.is_monotonic_increasing and g.x2.isna().all()
assert [e for e in log if e["kind"] == "display_geometry"][-1]["window"]["pixels"] == [
    1920,
    1080,
]
blink = []
with asc.open(errors="replace") as stream:
    for row in stream:
        if row.startswith("EBLINK"):
            blink.append(float(row.split()[2]))
blink = np.array(blink) / 1000 + g.t_unix.iloc[0] - g.tracker_ms.iloc[0] / 1000
live = pd.read_csv(src / "gaze/gaze_events.csv")
visible = g.x.between(0, 1919) & g.y.between(0, 1079)
left, right, top, bottom = (
    0.016 * 1080,
    1920 - (0.04 + 0.37 + 0.028) * 1080,
    0.052 * 1080,
    0.993 * 1080,
)
code = visible & g.x.between(left, right) & g.y.between(top, bottom)
fig, ax = plt.subplots(4, 4, figsize=(13, 9))
for i, r in tr.iterrows():
    s = slice(*g.t_unix.searchsorted([r.onset, r.end_unix]))
    v = visible.iloc[s]
    q = g.iloc[s]
    missing = q.x.isna()
    stops = np.flatnonzero(np.diff(np.r_[False, ~v.values, False]))
    gaps = (stops[1::2] - stops[::2]) / rate
    ff = fix[fix.mid_unix.ge(r.onset) & fix.mid_unix.lt(r.end_unix)]
    metrics = dict(
        samples=len(q),
        missing=missing.mean(),
        outside=1 - v.mean() - missing.mean(),
        visible=v.mean(),
        code_share=code.iloc[s].sum() / max(1, v.sum()),
        max_gap_s=max(gaps, default=0),
        gaps_200ms=(gaps >= 0.2).sum(),
        fixations=len(ff),
        fix_ms=ff.duration_ms.median(),
        pupil=q.pupil[v].median(),
        blinks=((blink >= r.onset) & (blink < r.end_unix)).sum(),
    )
    for key, value in metrics.items():
        tr.loc[i, key] = value
    axis = ax.flat[i]
    axis.hist2d(
        q.x[v],
        q.y[v],
        bins=(64, 36),
        range=((0, 1920), (0, 1080)),
        norm="log",
        cmap="magma",
    )
    axis.plot(
        [left, right, right, left, left],
        [top, top, bottom, bottom, top],
        lw=0.8,
        color="cyan",
    )
    axis.set(
        title=f"{r.task_id} · {v.mean():.0%} на экране",
        ylim=(1080, 0),
        xticks=[],
        yticks=[],
    )
for axis in ax.flat[len(tr) :]:
    axis.axis("off")
section(
    "07 / EyeLink",
    f"Левый глаз, {rate:.0f} Гц, {len(g):,} отсчётов. Одна метка NEURO_SE_UNIX, "
    "дрейф отдельно не измерен. Две записи за миллисекунду сохранены. "
    f"На всём EDF в пределах экрана {visible.mean():.1%}, без координат или положительной площади зрачка {g.x.isna().mean():.1%}. "
    f'EFIX {len(fix)}, EBLINK {len(blink)}. В журнале ПК {live.event.eq("blink_start").sum()} начал моргания и '
    f'{live.event.eq("look_away").sum()} переходов в состояние потери или выхода. '
    "Очки могли повлиять на запись, установить причину потерь по этой сессии нельзя. "
    "Рамка соответствует панели кода из _code_viewport. Доля code_share рассчитана среди видимых точек. "
    "Шкала плотности логарифмическая, отдельная для каждой карты. Координаты не дают надёжной привязки к строке. "
    "Фиксации отнесены по середине, моргания по началу. max_gap_s — самая длинная серия невалидных или внеэкранных отсчётов.",
    tr[
        [
            "task_id",
            "missing",
            "outside",
            "visible",
            "code_share",
            "max_gap_s",
            "gaps_200ms",
            "fixations",
            "fix_ms",
            "blinks",
        ]
    ],
)
fig.tight_layout()
plot(fig, "gaze")

# %% Взгляд и области интереса по методике 12 декабря
from eda import gaze_overview

section(
    "07а / Координаты и площадь зрачка",
    "Вся запись, включая интервалы между заданиями. Для временных графиков взят каждый пятый отсчёт. Плотность построена по всем видимым точкам.",
)
gaze_overview(g, bounds, out)
embed("gaze_time")
embed("gaze_density")
export(fix, "fixations")
g[["tracker_ms", "t_unix", "x", "y", "pupil"]].assign(on_screen=visible).to_csv(
    out / "gaze_clean.csv.gz",
    index=False,
    compression={"method": "gzip", "compresslevel": 1},
    float_format="%.6f",
)

# Геометрия UIManager._apply_task_layout в единицах высоты окна.
side = right + 0.028 * 1080
edge = 1920 - 0.04 * 1080
boxes = {
    "code": (left, top, right, bottom),
    "badge": (side, 0.015 * 1080, edge, 0.075 * 1080),
    "answer": (side, 0.52 * 1080, edge, 0.61 * 1080),
    "next": (side, 0.655 * 1080, edge, 0.745 * 1080),
}
from replay import load_recorded_pilot_tasks

tasks = load_recorded_pilot_tasks()
pages = [e for e in log if e["kind"] == "code_page"]
assert len(pages) == len(tr) and all(e["text"] == "fit 1" for e in pages)
rows = []
section(
    "07б / Взгляд поверх кода",
    "Восстановлены границы панелей по разметке PsychoPy и текст из pilot_tasks.json. Строки отрисованы приближённо. Голубые точки — выборка отсчётов, золотые круги — центры фиксаций EFIX, площадь зависит от длительности. Пронумерованы первые 12 видимых фиксаций. Номера обозначают порядок, не строки кода. Все задания показаны в порядке предъявления.",
)
for r, page in zip(tr.itertuples(), pages):
    task = tasks[r.task_id]
    lines = task["code_text"].splitlines()
    assert (
        page["task_id"] == r.task_id
        and page["extra"] == f"lines=1-{len(lines)} first_offset=0"
    )
    assert set(task["bug_lines"]) == set(json.loads(r.bug_lines))
    lo, hi = g.t_unix.searchsorted([r.onset, r.end_unix])
    q = g.iloc[lo:hi]
    q = q.loc[visible.iloc[lo:hi]]
    ff = fix.loc[
        fix.mid_unix.ge(r.onset)
        & fix.mid_unix.lt(r.end_unix)
        & fix.x.between(0, 1919)
        & fix.y.between(0, 1079)
    ].sort_values("mid_unix")
    row = dict(task_id=r.task_id, valid_samples=len(q), visible_fixations=len(ff))
    fig, ax = plt.subplots(figsize=(16, 9))
    ax.set_facecolor("#142238")
    for key, (x0, y0, x1, y1) in boxes.items():

        def inside(data):
            return data.x.between(x0, x1) & data.y.between(y0, y1)

        count = int(inside(q).sum())
        row[key + "_samples"] = count
        row[key + "_pct"] = 100 * count / len(q)
        row[key + "_fix"] = int(inside(ff).sum())
        ax.plot([x0, x1, x1, x0, x0], [y0, y0, y1, y1, y0], c="#8199ad", lw=1)
        if key != "code":
            ax.text(
                (x0 + x1) / 2,
                (y0 + y1) / 2,
                {"badge": r.label_text, "answer": "Поле ответа", "next": "Далее"}[key],
                ha="center",
                va="center",
                color="white",
                fontsize=12,
            )
    rows.append(row)
    for k, line in enumerate(lines):
        ax.text(
            left + 43,
            top + 16 + k * (bottom - top - 32) / len(lines),
            f"{k+1:2}  {line}",
            va="top",
            family="DejaVu Sans Mono",
            fontsize=11,
            color="#e1e9f1",
        )
    thin = q.iloc[:: max(1, len(q) // 2500)]
    ax.scatter(thin.x, thin.y, s=5, color="#33dbff", alpha=0.22, zorder=4)
    ax.scatter(
        ff.x,
        ff.y,
        s=(ff.duration_ms * 0.32).clip(12, 245),
        color="#ffbb34",
        alpha=0.35,
        zorder=5,
    )
    for j, point in enumerate(ff.head(12).itertuples(), 1):
        ax.annotate(
            str(j),
            (point.x, point.y),
            xytext=(4, 4),
            textcoords="offset points",
            color="white",
            zorder=6,
        )
    ax.set(
        xlim=(0, 1920),
        ylim=(1080, 0),
        aspect="equal",
        title=f"{r.task_id} · {r.label_text} · {r.total_duration_sec:.1f} с",
    )
    parts.append(
        f'<details open><summary>{r.task_id} · код {row["code_pct"]:.1f}% · плашка {row["badge_pct"]:.2f}% · {len(ff)} фиксаций на экране</summary>'
    )
    plot(fig, r.task_id)
    parts.append("</details>")
aoi = pd.DataFrame(rows)
assert np.allclose(aoi.code_pct, 100 * tr.code_share)
assert (aoi.filter(regex="_pct$").sum(axis=1) <= 100.0001).all()
export(aoi, "aoi")
section(
    "07в / Куда смотрел участник",
    "Доли в процентах от всех отсчётов на экране. Остаток приходится на другие участки экрана. badge_fix — число центров фиксаций внутри узкой рамки плашки. Нулевое значение не доказывает, что участник её не видел.",
    aoi[
        [
            "task_id",
            "code_pct",
            "badge_pct",
            "answer_pct",
            "next_pct",
            "badge_fix",
            "answer_fix",
            "next_fix",
        ]
    ],
)
fig, axes = plt.subplots(2, 1, figsize=(12, 5), sharex=True)
axes[0].bar(aoi.task_id, aoi.code_pct, color="#00857c")
axes[0].set_ylabel("Код, %")
for key, title in [("badge", "Плашка"), ("answer", "Ответ"), ("next", "Далее")]:
    axes[1].plot(aoi.task_id, aoi[key + "_pct"], "o-", label=title)
axes[1].legend(ncol=3)
axes[1].set_ylabel("Доля на экране, %")
plot(fig, "areas")

# %% Сравнение условий и проверка устойчивости
tr["blink_min"] = 60 * tr.blinks / tr.total_duration_sec
tr["eeg_share"] = tr.retained / tr.windows
tr["bugs"] = tr.hit_count + tr.miss_count
tr["fix_min"] = 60 * tr.fixations / tr.total_duration_sec
export(tr, "trials")
main = tr.iloc[1:].copy()
assert np.allclose(tr.visible + tr.outside + tr.missing, 1)
assert np.allclose(tr.samples / rate, tr.end_unix - tr.onset, atol=0.05)
metrics = [
    "total_duration_sec",
    "bugs",
    "hit_count",
    "false_alarm_count",
    "miss_count",
    "visible",
    "code_share",
    "blink_min",
    "fix_ms",
    "eeg_share",
    "theta",
    "alpha",
    "beta",
    "alpha_nominal",
]
balance = pd.crosstab(main.badge, main.difficulty).reset_index()
section(
    "08 / Что можно сравнить",
    "Плашки описывают показанное сообщение. Происхождение кода по ним не устанавливается. "
    "Один участник видел разные задачи. Уровень hard встречается только под плашкой «Человек», часть уровней не заполнена. "
    "Проверяем устойчивость описательных разностей, без проверки групповых гипотез.",
    balance,
)
rows = []
for key in metrics:

    def diff(frame):
        m = frame.groupby("badge")[key].mean()
        return m["ИИ"] - m["Человек"]

    loo = [diff(main.drop(i)) for i in main.index]
    means = main.groupby("badge")[key].mean()
    rows.append(
        dict(
            metric=key,
            AI=means["ИИ"],
            human=means["Человек"],
            delta=diff(main),
            min_LOO=min(loo),
            max_LOO=max(loo),
        )
    )
contrasts = pd.DataFrame(rows)
export(contrasts, "contrasts")
section(
    "09 / Среднее по заданиям",
    "Каждое задание имеет один голос. Δ = ИИ минус человек. "
    "Крайние значения LOO получены исключением по одному заданию. Это проверка чувствительности, без доверительных интервалов. "
    "Доли указаны от 0 до 1. alpha_nominal пересчитана на номинальной шкале времени.",
    contrasts,
)
fig, axes = plt.subplots(2, 3, figsize=(13, 6))
for axis, key, title in zip(
    axes.flat,
    [
        "total_duration_sec",
        "false_alarm_count",
        "visible",
        "blink_min",
        "alpha",
        "eeg_share",
    ],
    [
        "Время, с",
        "Лишние отметки",
        "На экране, доля",
        "Моргания/мин",
        "Альфа, дБ",
        "ЭЭГ, доля окон",
    ],
):
    for j, badge in enumerate(["ИИ", "Человек"]):
        data = main.loc[main.badge == badge, key]
        axis.scatter(
            j + np.linspace(-0.11, 0.11, len(data)),
            data,
            color=["#00857c", "#6350a8"][j],
        )
        axis.hlines(data.mean(), j - 0.25, j + 0.25, color="black")
    axis.set(
        xticks=[0, 1], xticklabels=["ИИ", "Человек"], title=title, xlim=(-0.5, 1.5)
    )
fig.tight_layout()
plot(fig, "contrasts")
section(
    "10 / Где теряется взгляд",
    "Доля точек на экране в каждой десятой части задания. "
    "Под картой сопоставлены доли видимых точек и оставленных окон ЭЭГ. Низкое покрытие одной модальности не исключает другую.",
)
fig, ax = plt.subplots(2, 1, figsize=(12, 6))
coverage = []
for r in tr.itertuples():
    edges = g.t_unix.searchsorted(np.linspace(r.onset, r.end_unix, 11))
    coverage.append([visible.iloc[i:j].mean() for i, j in zip(edges, edges[1:])])
export(
    pd.DataFrame(coverage, index=tr.task_id, columns=range(1, 11)).reset_index(),
    "eye_deciles",
)
im = ax[0].imshow(coverage, aspect="auto", vmin=0, vmax=1, cmap="viridis")
ax[0].set_yticks(range(len(tr)), tr.task_id)
ax[0].set_xticks(range(10), range(1, 11))
fig.colorbar(im, ax=ax[0], label="На экране")
ax[1].plot(tr.task_id, tr.visible, "o-", label="Взгляд")
ax[1].plot(tr.task_id, tr.eeg_share, "o-", label="ЭЭГ")
ax[1].set_ylim(0, 1.1)
ax[1].legend(loc="lower right")
fig.tight_layout()
plot(fig, "coverage")
worst = main.loc[main.visible.idxmin()]
summary = (
    f"Из {len(main)} основных заданий полностью верно решено {main.all_correct.sum()}. "
    f"Найдены {tp} из {tp+fn} ошибочных строк, лишних отметок {fp}. "
    f"В основных заданиях на экран приходится {np.average(main.visible,weights=main.samples):.1%} отсчётов взгляда. "
    f"Минимум у {worst.task_id} ({worst.visible:.1%}). "
    f"По ЭЭГ осталось {int(main.retained.sum())} из {int(main.windows.sum())} полных окон основных заданий, {keep.sum()} каналов."
)
duration = contrasts.iloc[0]
summary += (
    f" Среднее время под плашкой «ИИ» выше на {duration.delta:.1f} с. При исключении по одному заданию "
    f"разность меняется от {duration.min_LOO:.1f} до {duration.max_LOO:.1f} с. Направление неустойчиво. "
    f"Наиболее чувствительно к выбору часов задание {main.loc[main.same_windows.idxmin(),'task_id']}. "
    f"Совпадают лишь {main.same_windows.min():.0%} его оставленных окон. "
    "Связать различия с одной плашкой по этому пилоту нельзя."
)
section(
    "11 / Перед следующей записью",
    "Сверить монтаж и контакт TP10, сохранить перечень физических каналов и единицы. "
    "Записать общие метки в начале и конце каждого задания в обе системы и проверить задержку. "
    "Сохранить результат валидации EyeLink и проверять дрейф между блоками. "
    "На вводной задаче проверить понимание нумерации строк и возможности пустого ответа. "
    "Проверить ключ по показанному тексту. Распределять плашки с учётом сложности и числа ошибок.",
)
section(
    "Методика",
    f'Продолжение <code>analysis/eda.py</code>. По структуре <a href="{ref}">ReadyDataAnalysis.ipynb</a> '
    "адаптированы инвентаризация, контроль качества, фильтрация для просмотра, эпохи, канальные и частотные карты, "
    "совместная динамика, сравнение условий и экспорт. Оптические преобразования и гемодинамическая модель fNIRS здесь неприменимы. "
    "При такой синхронизации и одном участнике анализ ограничен описанием сессии.",
)
html = """<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Neuro-SE · Пилот 18 декабря</title><style>
body{max-width:1120px;margin:auto;padding:4vw;color:#193044;background:#f6f9fa;font:17px/1.55 system-ui}
h1,h2{line-height:1.2}h2{margin-top:2em;color:#075e61}header{background:#12354a;color:white;padding:2em;border-radius:16px}
img{width:100%;margin:16px auto;display:block;max-height:850px;object-fit:contain}
div,details{overflow:auto}summary{cursor:pointer;padding:7px;color:#075e61;font-weight:600}details{border-bottom:1px solid #d3e2e4}table{width:100%;border-collapse:collapse;font-size:14px}
td,th{padding:7px;white-space:nowrap;text-align:right}th{background:#d7e9e9}tr:nth-child(even){background:white}
</style><header>NEURO-SE · 18.12.2026 · N = 1<h1>Пилот поиска ошибок в коде</h1>"""
(out / "index.html").write_text(
    html + summary + "</header>" + "".join(parts) + "</html>", encoding="utf-8"
)
from replay import refresh
refresh(out)
print(summary)
print(contrasts.round(3).to_string(index=False))
