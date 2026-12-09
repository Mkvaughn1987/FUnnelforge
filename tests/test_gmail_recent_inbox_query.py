"""The reply/bounce scan must see mail that Gmail filters file away from the
Inbox (labels that skip the Inbox), not only the Inbox itself."""
import json
import urllib.parse
from unittest import mock

import gmail_oauth


class _Resp:
    def __init__(self, payload):
        self._b = json.dumps(payload).encode()

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_query_covers_all_received_mail():
    seen = []

    def fake_urlopen(req, timeout=0):
        seen.append(req.full_url)
        return _Resp({})

    with mock.patch.object(gmail_oauth.urllib.request, "urlopen", fake_urlopen):
        assert gmail_oauth.get_recent_inbox("tok", since_minutes=15) == []

    q = urllib.parse.parse_qs(urllib.parse.urlparse(seen[0]).query)["q"][0]
    assert "in:inbox" not in q
    assert "-in:sent" in q and "-in:drafts" in q
    assert "after:" in q
