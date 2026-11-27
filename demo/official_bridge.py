"""Route outgoing HTTP requests to the actual organizer ASGI apps without opening ports."""
import io
import json
import os
import runpy
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from unittest.mock import patch

from fastapi.testclient import TestClient

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root), str(root/'vendor/neurodvs')]
os.environ['MOCK_DATA_PATH'] = str(root/'fixtures/vehicles.json')
os.environ.update(ML_API_BASE_URL='http://ml.test', TOIR_API_BASE_URL='http://toir.test')

from mock_ml.app import app as ml
from mock_toir.app import app as toir


class Response(io.BytesIO):
    def __init__(self, res):
        super().__init__(res.content)
        self.status = res.status_code


def post(req, *, timeout, ticket):
    url = urlsplit(req.full_url)
    result = clients[url.netloc].request(req.get_method(),url.path,json=json.loads(req.data))
    if result.status_code >= 400:
        raise HTTPError(req.full_url,result.status_code,result.text,result.headers,Response(result))
    return Response(result)


with TestClient(ml) as ml_client, TestClient(toir) as toir_client:
    clients = {'ml.test':ml_client,'toir.test':toir_client}
    with patch('neuro_api._open_service',side_effect=post):
        runpy.run_path(str(root/'tools/browser_bridge.py'),run_name='__main__')
