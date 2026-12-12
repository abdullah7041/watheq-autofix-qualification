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
    if os.environ['ISSUE'] == '2263':
        if os.environ.get('OPENROUTER_API_KEY', 'synthetic') == 'synthetic' or os.environ.get('TRIAL_SHA') != os.environ['GITHUB_SHA'] or os.environ['RELEASE'] != os.environ['GITHUB_SHA']:
            raise SystemExit('Trial revision not approved')
        # This isolated key must be capped independently of the production credential.
        original = incident.budget_status
        def trial(data):
            if data.get('limit') != 0.50:
                return 'budget_unconfirmed'
            status = original(data)
            if status != 'budget_unconfirmed':
                with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as out:
                    print('Trial allowance remaining (USD)', data['limit_remaining'], file=out)
            return status
        with patch.object(incident, 'budget_status', side_effect=trial):
            incident.budget()
        raise SystemExit(0)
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
