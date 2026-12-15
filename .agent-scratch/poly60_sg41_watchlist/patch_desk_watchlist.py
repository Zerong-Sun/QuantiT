#!/usr/bin/env python3
from pathlib import Path
import re
app_path = Path('/Users/kongde/project-b/QuantiT/web/src/App.tsx')
css_path = Path('/Users/kongde/project-b/QuantiT/web/src/styles.css')
text = app_path.read_text(encoding='utf-8')
q = chr(34)
nl = chr(10)
needle = 'import { TrendLinePanel } from ' + q + './components/TrendLinePanel' + q + ';'
insert = needle + nl + 'import { Poly60Sg41Watchlist } from ' + q + './components/Poly60Sg41Watchlist' + q + ';'
if 'Poly60Sg41Watchlist' not in text:
    if needle not in text: raise SystemExit('import needle missing')
    text = text.replace(needle, insert, 1)
helper_lines = [
  '  async function openWatchlistSymbol(book: string, nextSymbol: string) {',
  '    if (submitting) return;',
  '    setMarket(book);',
  '    setInterval(' + q + '1d' + q + ');',
  '    const match = strategies.find((s) => s.book_id === book) ?? strategies.find((s) => s.markets.includes(book));',
  '    if (match) {',
  '      setStrategyId(match.id);',
  '    }',
  '    await loadSymbol(book, nextSymbol, ' + q + '1d' + q + ');',
  '  }',
]
helper = nl + nl.join(helper_lines) + nl
if 'openWatchlistSymbol' not in text:
    marker = '  async function switchMarket(id: string) {'
    idx = text.find(marker)
    if idx < 0: raise SystemExit('switchMarket missing')
    text = text[:idx] + helper + nl + text[idx:]
panel_lines = [
  '        <Poly60Sg41Watchlist',
  '          currentSymbol={symbol}',
  '          currentMarket={market}',
  '          disabled={submitting || symbolLoading}',
  '          onOpen={(book, next) => { void openWatchlistSymbol(book, next); }}',
  '        />',
]
panel = nl.join(panel_lines) + nl
if '<Poly60Sg41Watchlist' not in text:
    pat = r'\{page === ' + q + 'desk' + q + r' \? \(\s*<main className=' + q + 'dashboard desk-dashboard' + q + r' aria-busy=\{blotterLoading\}>'
    m = re.search(pat, text)
    if not m: raise SystemExit('desk main marker missing')
    pos = m.start()
    block = '{page === ' + q + 'desk' + q + ' ? (' + nl + panel + '      ) : null}' + nl + '      '
    text = text[:pos] + block + text[pos:]
app_path.write_text(text, encoding='utf-8')
print('App.tsx patched')
print('has import', ('from ' + q + './components/Poly60Sg41Watchlist' + q) in text)
print('has openWatchlistSymbol', 'openWatchlistSymbol' in text)
print('has jsx', '<Poly60Sg41Watchlist' in text)
css = css_path.read_text(encoding='utf-8')
css_block = nl + '/* observation watchlist on desk */' + nl
css_block += '.obs-watchlist { margin: 0 28px 14px; border: 1px solid var(--line); border-radius: 10px; background: var(--panel); padding: 12px 14px; }' + nl
css_block += '.obs-watchlist-head { display: flex; flex-wrap: wrap; gap: 10px 16px; justify-content: space-between; align-items: flex-start; }' + nl
css_block += '.obs-watchlist-head .hint { display: block; margin-top: 2px; color: var(--ink-muted); font-size: 12px; line-height: 1.45; }' + nl
css_block += '.obs-watchlist-head .hint.warn { color: #8a5a2b; }' + nl
css_block += '.obs-watchlist-tabs, .obs-watchlist-filters { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-top: 8px; }' + nl
css_block += '.obs-watchlist-tabs button, .obs-watchlist-filters button { font-size: 12px; padding: 4px 10px; }' + nl
css_block += '.obs-watchlist-tabs button.active, .obs-watchlist-filters button.active { border-color: #28725a; background: #f3f9f5; }' + nl
css_block += '.obs-watchlist-table-wrap { max-height: 280px; overflow: auto; margin-top: 8px; border: 1px solid #e6ece8; border-radius: 8px; }' + nl
css_block += '.obs-watchlist-table { width: 100%; border-collapse: collapse; font-size: 12px; }' + nl
css_block += '.obs-watchlist-table th, .obs-watchlist-table td { padding: 6px 8px; border-bottom: 1px solid #eef2ef; text-align: left; white-space: nowrap; }' + nl
css_block += '.obs-watchlist-table th { position: sticky; top: 0; background: #f7faf8; z-index: 1; font-weight: 600; color: #3d4a44; }' + nl
css_block += '.obs-watchlist-table tr.active { background: #eef7f1; }' + nl
css_block += '.obs-watchlist-table td.pos { color: #1f7a4c; }' + nl
css_block += '.obs-watchlist-table td.neg { color: #b44e43; }' + nl
css_block += '.obs-watchlist p.hint { margin: 8px 0 0; color: var(--ink-muted); font-size: 12px; }' + nl
css_block += '@media (max-width: 760px) { .obs-watchlist { margin: 0 16px 12px; } }' + nl
if 'obs-watchlist' not in css:
    css_path.write_text(css + css_block, encoding='utf-8')
    print('styles.css appended')
else:
    print('styles.css already has obs-watchlist')
