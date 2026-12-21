"""Authenticated controls for the optional local model workspace."""

import httpx
from fastapi import APIRouter, Depends, HTTPException

from companion.core.local_inference import MemoryProtection, Options, telemetry
from companion.routers.common import make_auth_dependency


def create_local_inference_router(config, manager):
    router = APIRouter(prefix='/api/local-inference', dependencies=[Depends(make_auth_dependency(config.get('env', {}).get('ui_auth_token')))])

    def run(action, *args, **kw):
        try:
            return action(*args, **kw)
        except (ValueError, OSError) as exc:
            raise HTTPException(400, str(exc)) from None
        except httpx.HTTPError:
            raise HTTPException(502, 'The managed endpoint did not respond successfully') from None

    @router.get('/models')
    def models():
        return {'models': manager.models(), 'presets': run(manager.presets), 'enabled': bool(manager.engines),
                'llama_fit_targets': manager.llama_fit_targets()}

    @router.get('/protection')
    def protection():
        return run(manager.protection)

    @router.put('/protection')
    def save_protection(policy: MemoryProtection):
        return run(manager.save_protection, policy)

    @router.get('/status')
    def status():
        return manager.status()

    @router.get('/telemetry')
    def hardware():
        return telemetry(manager.status()['pid'])

    @router.get('/log')
    def log():
        return {'text': run(manager.tail)}

    @router.post('/load', status_code=202)
    def load(options: Options):
        run(manager.start, options)
        return manager.status(refresh=False)

    @router.post('/plan', status_code=202)
    def plan(options: Options):
        run(manager.start, options, plan=True)
        return manager.status(refresh=False)

    @router.post('/restart', status_code=202)
    def restart():
        run(manager.restart)
        return manager.status(refresh=False)

    @router.post('/unload')
    def stop():
        run(manager.stop)
        return manager.status(refresh=False)

    @router.post('/cancel')
    def cancel(planner_pid: int | None = None):
        if planner_pid is None:
            return stop()
        # Check ownership and cancel in the same critical section as a load.
        with manager.guard:
            current = manager.status()
            if current['state'] == 'planning' and current['pid'] == planner_pid:
                return stop()
            return current

    @router.post('/test')
    def test():
        return run(manager.test)

    @router.put('/preset')
    def preset(options: Options):
        run(manager.save, options)
        return {'saved': True}

    return router
