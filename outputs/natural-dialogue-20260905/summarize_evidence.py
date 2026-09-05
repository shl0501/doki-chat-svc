"""Descriptive execution metrics; never an automatic naturalness grade."""
from __future__ import annotations

import json
import statistics
from pathlib import Path

root = Path(__file__).resolve().parent
runs = []
for path in sorted(root.glob('*/results.jsonl')):
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    successful = [r for r in rows if 'output' in r and 'error' not in r]
    ttfts = [r['output']['timeToFirstTokenMs'] for r in successful]
    lengths = [len(r['output']['text']) for r in successful]
    runs.append({
        'directory': str(path.parent.relative_to(root)),
        'attempts': len(rows),
        'uniqueCaseIds': len({r['caseId'] for r in rows}),
        'providerSuccess': len(successful),
        'errors': [{'caseId': r['caseId'], 'error': r.get('error')}
                   for r in rows if 'error' in r],
        'formatPass': sum(r.get('deterministicSignals', {}).get('formatValidator') == 'PASS'
                          for r in successful),
        'medianTimeToFirstTokenMs': statistics.median(ttfts) if ttfts else None,
        'medianCharacters': statistics.median(lengths) if lengths else None,
        'meanCharacters': round(statistics.mean(lengths), 2) if lengths else None,
        'models': sorted({r['output']['model'] for r in successful}),
        'inputTokens': sum(r['output'].get('usage', {}).get('input_tokens', 0)
                           for r in successful),
        'outputTokens': sum(r['output'].get('usage', {}).get('output_tokens', 0)
                            for r in successful),
        'totalTokens': sum(r['output'].get('usage', {}).get('total_tokens', 0)
                           for r in successful),
    })
summary = {'schemaVersion': 'natural-dialogue-descriptive-run-metrics-v1',
           'interpretation': 'Execution and length/latency diagnostics only; not quality scores.',
           'runs': runs}
(root / 'run-metrics.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n')
print(json.dumps({'arms': len(runs), 'attempts': sum(r['attempts'] for r in runs),
                  'success': sum(r['providerSuccess'] for r in runs)}))
