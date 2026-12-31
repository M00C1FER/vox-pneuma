"""Counts only. Do not interpolate provider, prompt, filenames, or run identifiers."""

from datetime import datetime, timezone

STATES = (
    ("running", "Running"),
    ("claimed", "Answered"),
    ("attested", "File matched"),
    ("failed", "Failed"),
    ("cancelled", "Cancelled"),
    ("unknown", "Uncertain"),
)


def summary(counts):
    return "  ".join(f"{key} {int(counts.get(key, 0))}" for key, _ in STATES)


def html(counts):
    total = sum(int(counts.get(k, 0)) for k, _ in STATES)
    when = datetime.now(timezone.utc).strftime("%Y-%m-%d · %H:%M UTC")
    rows = []
    for i, (key, title) in enumerate(STATES, 1):
        n = int(counts.get(key, 0))
        share = (n / total if total else 0) * 100
        rows.append(
            f'<tr><th scope="row"><small>{i:02}</small>{title}</th><td>{n}</td>'
            f'<td><div aria-hidden="true"><i style="width:{share:.3f}%"></i></div>'
            f"<span>{share:.1f}%</span></td></tr>"
        )
    return (
        """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Run ledger · Vox Pneuma</title><style>
:root{color-scheme:light dark;--base:#f6f4ef;--ink:#182826;--muted:#515f59;--line:#d2d6cd;--mark:#126556}
@media(prefers-color-scheme:dark){:root{--base:#101a18;--ink:#f4f6ef;--muted:#b5c1b9;--line:#374840;--mark:#7dd7b0}}
body{margin:0;background:var(--base);color:var(--ink);font:16px/1.5 'Aptos','Liberation Sans',sans-serif}
main{max-width:52rem;margin:auto;padding:clamp(1rem,5vw,4rem)}header,footer{display:flex;justify-content:space-between;gap:.5rem;flex-wrap:wrap}
header,small,footer,td,caption{font:14px/1.6 'DejaVu Sans Mono',monospace;font-variant-numeric:tabular-nums}
header{padding-block:1rem;border-block-start:3px solid var(--ink);color:var(--muted)}header b{color:var(--mark);letter-spacing:.08em}
h1{font:normal clamp(2.2rem,6vw,3.3rem)/1.15 Georgia,serif;letter-spacing:-.04em;margin:2rem 0 .5rem}
table{width:100%;border-collapse:collapse;text-align:left;margin:2rem 0}caption{text-align:left;color:var(--muted)}
th,td{padding:.85rem 0;border-bottom:1px solid var(--line)}thead th{color:var(--muted);font-size:.85rem}
small{display:inline-block;margin-right:1rem;color:var(--muted)}td,th:not(:first-child){text-align:right}
td:last-child,th:last-child{width:48%;padding-left:5%}td div{display:inline-block;width:calc(100% - 5em);height:.5rem;vertical-align:middle;background:var(--line)}
i{display:block;background:var(--mark);height:100%}span{display:inline-block;width:5em}footer{border-top:1px solid var(--ink);padding-top:1rem;color:var(--muted)}
p{max-width:62ch;color:var(--muted)}@media(max-width:490px){small,td div{display:none}td:last-child,th:last-child{width:auto}td,header,footer{font-size:12px}}
</style></head><body><main>"""
        + f"""<header><b>VOX / PNEUMA</b><time>{when}</time></header>
<h1>Run ledger</h1><p>Local state when this report was exported. No live updates.</p>
<table><caption>{total} recorded runs</caption><thead><tr><th scope="col">State</th><th scope="col">Runs</th><th scope="col">Share</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table>
<p>Answered means a model or diagnostic supplied an answer. File matched means an operator checked a file against that answer. Neither confirms correctness.</p>
<footer>Offline snapshot <b>Counts only</b></footer></main></body></html>"""
    )
