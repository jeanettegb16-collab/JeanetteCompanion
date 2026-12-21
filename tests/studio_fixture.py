"""Disposable HTTP, storage and raster fixtures shared by targeted suites."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from companion.routers.chat import create_chat_router
from companion.routers.settings import create_settings_router
from companion.routers.studio import create_studio_router
from companion.routers.threads import create_threads_router


H = {'X-Auth-Token': 'fixture'}


def raster(size=(8, 8), color='green'):
    buf = BytesIO()
    Image.new('RGB', size, color).save(buf, 'PNG')
    return buf.getvalue()


class StudioFixture:
    def setUp(self):
        self.setup_studio_fixture()

    def setup_studio_fixture(self, configured_backups=False):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.cards, self.personas, self.threads, self.backups = [str(self.root / n) for n in ('cards', 'personas', 'threads', 'backups')]
        self.prompt = self.root / 'system_prompt.md'
        cfg = {'env': {'ui_auth_token': 'fixture'}, 'paths': {'system_prompt': str(self.prompt)}}
        injected = self.backups
        if configured_backups:
            cfg['paths'].update(data=str(self.root), backups=str(self.root / 'configured-backups'))
            injected = None
        self.calls = []
        self.controls = []

        class Provider:
            def chat(_, messages, **kwargs):
                self.calls.append(messages)
                self.controls.append(kwargs)
                return {'choices': [{'message': {'content': 'Fixture response'}}]}

        app = FastAPI()
        app.include_router(create_studio_router(cfg, self.cards, self.personas, self.threads, injected))
        app.include_router(create_chat_router(cfg, Provider(), self.cards, self.personas, self.threads))
        app.include_router(create_settings_router(cfg, self.cards, self.personas, injected))
        app.include_router(create_threads_router(cfg, self.threads))
        self.http = self.enterContext(TestClient(app))

    def call(self, method, path, *, headers=None, **kwargs):
        return self.http.request(method, '/api' + path, headers=H | (headers or {}), **kwargs).raise_for_status().json()

    def save(self, kind, identity, fields, **kwargs):
        return self.call('PUT', f'/studio/{kind}/{identity}', json={'fields': fields, **kwargs})
