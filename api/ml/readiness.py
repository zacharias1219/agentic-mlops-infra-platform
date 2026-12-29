"""Judge whether a table can teach a prediction, from a bounded sample of its rows.

This knows nothing about any particular table. The report holds counts, shares, column names
and date ranges, never a value from a cell, so it can be shown and passed on. These checks
find common problems. Passing them does not prove that the data is good.
"""

import re

import numpy as np
import pandas as pd

MIN_ROWS, MIN_CLASS, MAX_CLASSES = 50, 30, 20
# How well one column may predict the outcome before that looks like the answer itself.
TOO_GOOD = 0.98

# The earlier in the list, the more likely the column is the outcome.
OUTCOMES = (
    "outcome label target churn churned cancelled canceled cancellation failed failure fraud "
    "defaulted default broken broke converted conversion returned renewed lapsed attrition readmitted died "
    "survived won result left late status"
).split()
KNOWN = "as of snapshot observed observation reading measured recorded created event timestamp date".split()
BLANKS = r"\s*(n/?a|null|none|nan|nil|unknown|missing|tbd|-+|\?+|\.)?\s*"
NUMBER = r"\s*[-+]?(\d+([.,]\d+)*|\.\d+)([eE][-+]?\d+)?\s*%?\s*"
DATE = r"\s*(\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4})([T ].*)?"


def words(name):
    return re.findall(r"[a-z]+|\d+", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", str(name)).lower())


def rank(name, wanted):
    """Lower is a better match. None when nothing matches."""
    found = [wanted.index(word) for word in words(name) if word in wanted]
    return min(found) if found else None


def names_id(name):
    return bool({"id", "uuid", "guid", "key", "number", "code"} & set(words(name)[-1:]))


def percent(share):
    if 0 < share < 0.01:
        return "under 1%"
    if 0.99 < share < 1:
        return "over 99%"
    return f"{share:.0%}"


def day(seconds):
    """Dates travel as seconds, because databases allow years that Python does not."""
    try:
        return str(np.datetime64(int(seconds), "s").astype("datetime64[D]"))
    except (ValueError, OverflowError):
        return None


def outcomes(frame, kinds):
    """Columns that could say what happened, the most likely first."""
    choices = []
    for name in frame:
        values = frame[name].nunique()
        if kinds[name] == "date":
            fits = frame[name].isna().any()  # Filled in means that it happened.
        else:
            fits = kinds[name] in ("number", "boolean") or 2 <= values <= MAX_CLASSES
        if fits and values:
            choices.append(name)
    return choices


def guess_outcome(frame, kinds, choices):
    def score(name):
        few = kinds[name] != "date" and frame[name].nunique() <= MAX_CLASSES
        return (not few, rank(name, OUTCOMES))

    named = [n for n in choices if rank(n, OUTCOMES) is not None]
    named = [n for n in named if kinds[n] == "date" or frame[n].nunique() <= MAX_CLASSES]
    return min(named, key=score, default=None)


def guess_known(frame, kinds, outcome):
    """The date on which the rest of the row was known."""
    dates = [
        n for n in frame if kinds[n] == "date" and n != outcome and frame[n].notna().mean() >= 0.95
    ]

    def score(name):
        place = rank(name, KNOWN)
        return (len(KNOWN) if place is None else place, frame[name].median())

    return min(dates, key=score, default=None)


def coded(values, kind):
    """One number per value, with missing as a value of its own."""
    if kind in ("number", "date"):
        numbers = values.astype(float)
        low = numbers.min()
        return numbers.fillna((0 if np.isnan(low) else low) - 1e6).to_numpy().reshape(-1, 1)
    return pd.factorize(values.astype(str).where(values.notna()), sort=True)[0].reshape(-1, 1)


def giveaway(values, kind, truth, classes):
    """How well this one column predicts the outcome on rows it was not fitted on, up to 1."""
    from sklearn.model_selection import cross_val_score
    from sklearn.tree import DecisionTreeClassifier, DecisionTreeRegressor

    if classes:
        model = DecisionTreeClassifier(max_leaf_nodes=32, class_weight="balanced", random_state=0)
        scoring = "balanced_accuracy"
    else:
        model, scoring = DecisionTreeRegressor(min_samples_leaf=3, random_state=0), "r2"
    order = np.random.default_rng(0).permutation(len(truth))
    return cross_val_score(
        model, coded(values, kind)[order], truth[order], cv=3, scoring=scoring
    ).mean()


def quality(frame, kinds, keys, outcome, now, add):
    for name in frame:
        values, kind = frame[name], kinds[name]
        missing = values.isna().mean()
        filled = values.dropna()
        if missing == 1 and name == outcome:
            continue
        if missing == 1:
            add("warning", "quality", name, "Every value is missing.")
            continue
        if missing >= 0.05 and name != outcome:  # The outcome has checks of its own.
            add("warning", "quality", name, f"{percent(missing)} of the values are missing.")
        if kind == "other":
            add("note", "quality", name, "This type can't be used as it is. Its contents were not read.")
            continue
        if len(filled) > 1 and filled.nunique() == 1:
            add("note", "quality", name, "There is only one value in this column." + ("" if missing else " It can't help a prediction."))
        if kind == "date" and (late := (filled > now).mean()):
            add("note", "quality", name, f"{percent(late)} of the dates are in the future.")
        if kind == "text":
            text = filled.astype(str)
            blank = text.str.fullmatch(BLANKS, case=False)
            if blank.any():
                add("warning", "quality", name,
                    f"{percent(blank.mean())} of the values are blank or stand for missing, such as “N/A”.")
            text = text[~blank]
            if len(text):
                dates = text.str.fullmatch(DATE).mean()
                numbers = text.str.fullmatch(NUMBER).mean()
                for share, what in ((dates, "Dates"), (numbers, "Numbers")):
                    if share >= 0.9:
                        rest = f" {percent(1 - share)} of the values are something else." if share < 1 else ""
                        if what == "Dates" or not names_id(name):
                            add("warning", "quality", name, f"{what} are stored as text.{rest}")
                        break
        if names_id(name) and not keys and kind in ("number", "text"):
            repeated = filled.duplicated().mean()
            if 0 < repeated <= 0.05:
                add("warning", "quality", name, "Looks like an ID, but some rows share the same one.")
    if not keys and "other" not in kinds.values() and len(frame.columns) > 1:
        if copies := frame.duplicated().mean():
            add("warning", "quality", None, f"{percent(copies)} of the rows are exact copies of another row.")


def about_outcome(frame, kinds, outcome, known, whole, add):
    """Returns the truth to compare other columns with, or None when there is none to learn."""
    values = frame[outcome]
    if kinds[outcome] == "date":
        add("note", "outcome", outcome, "A filled-in date counts as “it happened” and an empty one as “it didn't”. "
            "The data can't show whether an empty one is simply not known yet.")
        values = values.notna()
    elif (missing := values.isna()).any():
        if missing.all():
            add("blocker", "outcome", outcome, "The outcome is missing in every row, so there is nothing to learn from.")
            return None
        add("warning", "outcome", outcome, f"The outcome is missing in {percent(missing.mean())} of the rows. They can't be used to learn.")
        if known:
            dates = frame[known]
            newest = dates >= dates.quantile(0.9)
            if newest.any() and not newest.all():
                recent, earlier = missing[newest].mean(), missing[~newest].mean()
                if recent >= 0.2 and recent >= 2 * earlier:
                    add("warning", "outcome", outcome,
                        f"In the newest rows {percent(recent)} have no outcome, against {percent(earlier)} before. "
                        "There may not have been enough time for it to happen.")
    counts = values.value_counts()
    if len(counts) == 1:
        where = "" if whole else " in the rows checked"
        add("blocker", "outcome", outcome, f"Every known outcome is the same{where}. Learning needs rows where it happened and rows where it didn't.")
        return None
    classes = len(counts) <= MAX_CLASSES
    if not classes and kinds[outcome] == "text":
        add("blocker", "outcome", outcome, f"There are {len(counts):,} different outcomes. That is too many to learn as categories.")
        return None
    if classes and counts.min() < MIN_CLASS:
        add("warning", "outcome", outcome, f"The rarest outcome appears in only {counts.min()} of the rows checked. {MIN_CLASS} or more is safer.")
    return values, classes


def leakage(frame, kinds, columns, outcome, known, learned, add):
    """Columns that hold the answer, or were filled in after the prediction would be made."""
    reasons = {}
    if known:
        for name in frame:
            if kinds[name] == "date" and name not in (known, outcome):
                both = frame[[known, name]].dropna()
                later = (both[name] > both[known]).mean() if len(both) else 0
                if later >= 0.05:
                    reasons[name] = [f"{percent(later)} of its dates are after {known}"]
    if learned:
        values, classes = learned
        usable = values.notna()
        truth = values[usable]
        truth = pd.factorize(truth)[0] if classes else truth.to_numpy(float)
        enough = len(truth) >= MIN_ROWS and (not classes or np.bincount(truth).min() >= 6)
        for name in frame if enough else ():
            if name in (outcome, known) or kinds[name] == "other":
                continue
            column = frame.loc[usable, name]
            # A tree can't generalise from an ID, and memorising one is not leakage.
            if column.nunique(dropna=False) < 2 or (kinds[name] == "text" and column.nunique() > len(column) / 2):
                continue
            if giveaway(column, kinds[name], truth, classes) >= TOO_GOOD:
                reasons.setdefault(name, []).append("it predicts the outcome almost perfectly by itself")
    for name, why in reasons.items():
        text = " and ".join(why)
        add("warning", "leakage", name, f"{text[0].upper() + text[1:]}. "
            "Leave it out unless it is known when you predict.")
    for column in columns:
        name = column["name"]
        if name in frame and name not in (outcome, known) and (names_id(name) or column.get("key")):
            seen = frame[name].dropna()
            if len(seen) and seen.nunique() >= 2 and len(seen) / seen.nunique() >= 2:
                add("note", "leakage", name, "The same one appears in several rows. Keep its rows together when "
                    "splitting the data, or the test will look better than it is.")


def assess(frame, columns, *, now, whole, outcome=None, known=None):
    """`columns` describe the frame. Dates in it are seconds since 1970."""
    kinds = {c["name"]: c["kind"] for c in columns}
    keys = [c["name"] for c in columns if c.get("key")]
    findings = []

    def add(level, area, column, text):
        findings.append(dict(level=level, area=area, column=column, text=text))

    frame = frame.copy()
    endless = {}
    for name, kind in kinds.items():
        if kind in ("number", "date"):
            endless[name] = np.isinf(frame[name].astype(float)).mean() if len(frame) else 0
            if endless[name]:
                frame[name] = frame[name].astype(float).replace([np.inf, -np.inf], np.nan)

    choices = outcomes(frame, kinds)
    dates = [n for n in frame if kinds[n] == "date" and frame[n].notna().any()]
    if outcome is None:
        outcome = guess_outcome(frame, kinds, choices)
    if known is None:
        known = guess_known(frame, kinds, outcome)
    if known == outcome:
        known = None

    if len(frame) < MIN_ROWS:
        size = "The table is empty." if not len(frame) else f"There are only {len(frame)} rows. {MIN_ROWS} is the least to learn from."
        add("blocker", "quality", None, size)
    learned = None
    if len(frame):
        if outcome:
            learned = about_outcome(frame, kinds, outcome, known, whole, add)
        else:
            add("blocker", "outcome", None, "No column looks like an outcome. Learning needs a record of what happened before. "
                + ("If there is one, choose it above." if choices else ""))
        if not known:
            add("warning", "outcome", None, "No date says when each row was known, so nobody can check that it came before the outcome.")
        leakage(frame, kinds, columns, outcome, known, learned, add)
        quality(frame, kinds, keys, outcome, now, add)
        for name, share in endless.items():
            if share:
                add("warning", "quality", name, f"{percent(share)} of the values can't be used, such as infinity or a date that doesn't exist. They were counted as missing.")
    # Nothing declares a key in a file. A complete, unique first or ID column probably is one.
    likely = None
    if whole and len(frame) and not keys:
        likely = next(
            (n for i, n in enumerate(frame) if (i == 0 or names_id(n)) and kinds[n] in ("number", "text")
             and frame[n].notna().all() and frame[n].is_unique),
            None,
        )
    order = ["blocker", "warning", "note"]
    findings.sort(key=lambda f: order.index(f["level"]))
    worst = findings[0]["level"] if findings else "note"
    return dict(
        verdict={"blocker": "Not ready", "warning": "Needs attention"}.get(worst, "No problems found"),
        outcome=outcome,
        known=known,
        outcomes=choices,
        dates=dates,
        findings=findings,
        columns=[
            dict(
                c,
                likely_key=c["name"] == likely,
                missing=float(frame[c["name"]].isna().mean()) if len(frame) else None,
                # Contents of these types are never read, only whether there is one.
                distinct=None if c["kind"] == "other" else int(frame[c["name"]].nunique()),
            )
            for c in columns
        ],
    )
