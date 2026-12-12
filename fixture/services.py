import io
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts/autofix'))
import incident

if os.environ['GITHUB_REPOSITORY'] != 'abdullah7041/watheq-autofix-qualification':
    raise SystemExit('Unexpected repository')
if sys.argv[1] == 'budget':
    data = dict(limit=5, limit_reset='monthly', include_byok_in_limit=True, limit_remaining=5)
    if os.environ['ISSUE'] == '2166':
        data['limit_remaining'] = 0
    if os.environ['ISSUE'] == '2167':
        del data['limit']
    with patch.object(incident, 'urlopen', return_value=io.BytesIO(json.dumps({'data': data}).encode())):
        incident.budget()
elif sys.argv[1] == 'report':
    with patch.object(incident, 'telegram'), patch.object(incident, 'sentry_comment'):
        incident.report()
else:
    raise SystemExit('Unknown command')
