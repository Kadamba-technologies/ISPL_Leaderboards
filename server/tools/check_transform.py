"""Testing only: runs every Season 3 match from replay.json through the live converter (as Season 4) and
compares the rows it makes with the Season 3 rows the Excel build made. Splits that both build from the
ball feed must match exactly; Overall rows come from the official scorecards in the Excel build, so small
differences there are the known feed-versus-scorecard gaps.

  python -I tools/check_transform.py
"""
import collections
import json
import sys
from pathlib import Path

SERVER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SERVER))
import transform  # noqa: E402

load = lambda n: json.load(open(SERVER / n, encoding="utf-8"))
hist, meta, rep, mapping = load("history.json"), load("history_meta.json"), load("replay.json"), load("replay_map.json")
d = transform.merge(hist, meta, rep, use_feed_ids=True)
idx = {m["id"]: i for i, m in enumerate(d["matches"])}
back = {idx[s4]: idx[s3] for s4, s3 in mapping.items() if s4 in idx}
hist_m = set(back.values())
rows = lambda k: [dict(zip(d[k]["cols"], r)) for r in d[k]["rows"]]
print(f"live season: {d['live']['matches']} matches, {d['live']['balls']} balls · new players {d['live']['new_players'] or 'none'} · new teams {d['live']['new_teams'] or 'none'}")


def compare(key, keyf, vals, fs=None, skip=lambda r: False):
    live, old = {}, {}
    for r in rows(key):
        if fs is not None and r.get("f") not in fs:
            continue
        if r["m"] in back and not skip(r):
            live[keyf({**r, "m": back[r["m"]]})] = tuple(r[v] for v in vals)
        elif r["m"] in hist_m and not skip(r):
            old[keyf(r)] = tuple(r[v] for v in vals)
    same = sum(1 for k in old if live.get(k) == old[k])
    only_old, only_live = [k for k in old if k not in live], [k for k in live if k not in old]
    diff = [(k, old[k], live[k]) for k in old if k in live and live[k] != old[k]]
    tag = "MATCH" if not (only_old or only_live or diff) else "differs"
    print(f"{key:5} {str(fs) if fs else '':9} {tag:8} same {same}/{len(old)} · missing {len(only_old)} · extra {len(only_live)} · different {len(diff)}"
          + (f" · e.g. {diff[0]}" if diff else "") + (f" · missing e.g. {only_old[0]}" if only_old else "") + (f" · extra e.g. {only_live[0]}" if only_live else ""))


K4 = lambda r: (r["p"], r["t"], r["m"], r["f"])
dnb = lambda r: r.get("f") == 0 and r.get("bf", 1) == 0 and r.get("out", 1) == 0
print("-- feed splits (must match exactly)")
compare("bat", K4, ["ru", "bf", "f4", "s6", "st", "db", "out"], {1, 2, 3})
compare("bowl", K4, ["bb", "rc", "wk", "md", "wd", "nb", "db", "sc", "stc"], {1, 2, 3})
compare("team", lambda r: (r["t"], r["m"], r["f"]), ["ru", "wk", "bf", "f4", "s6", "st", "db", "wd", "nb", "md"], {1, 2, 3})
compare("fld", K4, ["ct", "ro", "st"], {0, 1, 2, 3})
compare("pairs", lambda r: (r["b"], r["w"], r["m"]), ["balls", "runs", "out", "dot", "f4", "s6", "st"])
compare("bov", lambda r: (r["p"], r["t"], r["m"], r["o"]), ["ru", "bf", "f4", "s6", "st", "db", "out"])
compare("wov", lambda r: (r["p"], r["t"], r["m"], r["o"]), ["bb", "rc", "wk", "md", "wd", "nb", "db", "sc", "stc"])
compare("fov", lambda r: (r["p"], r["t"], r["m"], r["o"]), ["ct", "ro", "st"])
compare("ovf", lambda r: (r["m"], r["t"], r["o"]), ["f"])
compare("hat", lambda r: (r["m"], r["p"], r["bl"]), ["t", "n", "out"])
print("-- Overall (Excel uses the official scorecards; the live converter counts the balls)")
compare("bat", K4, ["ru", "bf", "f4", "s6", "out"], {0}, skip=dnb)
compare("bat", K4, ["b50"], {0}, skip=dnb)
compare("team", lambda r: (r["t"], r["m"], r["f"]), ["b50"], {0})
compare("bowl", K4, ["bb", "rc", "wk", "wd", "nb"], {0})
compare("team", lambda r: (r["t"], r["m"], r["f"]), ["ru", "wk"], {0})
print("-- 50-50 overs and partnerships (Excel: the 50-50 and Partnership sheets)")
compare("fifty", lambda r: (r["m"], r["t"], r["o"]), ["won", "w"])
compare("part", lambda r: (r["m"], r["t"], r["w"], min(r["a"], r["b"]), max(r["a"], r["b"])), ["ru", "out"])
print("-- match results")
diff = []
for m4, m3 in back.items():
    a, b = d["matches"][m4], d["matches"][m3]
    keys = ["a", "ra", "wa", "b", "rb", "wb", "w", "ca", "cb", "pp", "pt"]
    bad = [k for k in keys if a[k] != b[k]]
    if bad:
        diff.append((b["id"], {k: (b[k], a[k]) for k in bad}))
print(f"matches   {'MATCH' if not diff else 'differs'}   {len(back) - len(diff)}/{len(back)} identical" + (f" · e.g. {diff[:3]}" if diff else ""))
