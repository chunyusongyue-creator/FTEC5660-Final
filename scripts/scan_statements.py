import re
import json
from pathlib import Path
import pymupdf

HEADINGS = {
    'balance_sheet': ('合并资产负债表', ['应收账款', '存货', '资产总计']),
    'income_statement': ('合并利润表', ['营业收入', '营业成本', '净利润']),
    'cash_flow_statement': ('合并现金流量表', ['经营活动产生的现金流量净额']),
}

def main():
    layouts, output = {}, []
    paths = sorted(p for p in Path('data/raw').iterdir() if p.suffix.lower() == '.pdf')
    for path in paths:
        print(f'Scanning: {path.name}')
        results, selected = {}, set()
        with pymupdf.open(path) as doc:
            for i, page in enumerate(doc):
                text = page.get_text(sort=True)
                compact = re.sub(r'\s+', '', text)
                for key, (heading, metrics) in HEADINGS.items():
                    hits = sum(m in compact for m in metrics)
                    if heading not in compact or not hits:
                        continue
                    units = re.findall(r'(?:金额单位|单位)[:：]?(?:人民币)?(百万元|万元|千元|元)', compact)
                    results.setdefault(key, []).append({'page': i+1, 'metric_hits': hits, 'unit_candidates': units, 'preview': text[:400]})
                    selected.update(range(max(0,i-1), min(i+3,len(doc))))
            output.append(f'\nREPORT: {path.name}\n')
            for i in sorted(selected):
                output.append(f'\n--- PAGE {i+1} ---\n')
                output.append(doc[i].get_text(sort=True))
        layouts[path.name] = results
        for key in HEADINGS:
            print(f'  {key}: {[r["page"] for r in results.get(key, [])]}')
    folder = Path('data/processed')
    folder.mkdir(parents=True, exist_ok=True)
    (folder/'statement_layouts.json').write_text(json.dumps(layouts, ensure_ascii=False, indent=2), encoding='utf-8')
    (folder/'all_financial_statements.txt').write_text('\n'.join(output), encoding='utf-8')
    print(f'Reports scanned: {len(layouts)}')
    print('Statement scanning completed.')
    print('Financial statement export completed.')

if __name__ == '__main__':
    main()
