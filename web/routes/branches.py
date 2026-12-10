# Chat branches and the branch tree.
import os
from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from web import branches

from web.app import (
    _csrf,
    _drop_slot,
    _history,
    _read_body,
    _resolve_profile,
    _slot,
    require,
)


def build(ctx):
    router = APIRouter()
    st = ctx.st

    def _branch_root(user, name):
        return os.path.join(st.data_dir, "users", str(user["id"]), name)

    def _branch_state(user, name, is_group):
        # After a branch change the next read loads the chat from the newly active folder.
        _drop_slot(st, user, name)
        slot = _slot(st, user, name, is_group)
        with slot.lock:
            return {"messages": _history(slot.engine), **branches.listing(_branch_root(user, name))}

    @router.get("/api/branches")
    def branch_list(request: Request, character: str):
        user = require(request)
        name, _ = _resolve_profile(st, character, user)
        return branches.listing(_branch_root(user, name))

    @router.post("/api/branch")
    async def branch_fork(request: Request):
        # Copies the chat up to the chosen message and opens the copy. The main chat is left as it was.
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)

        def work():
            slot = _slot(st, user, name, is_group)
            if not slot.lock.acquire(blocking=False):
                raise HTTPException(409, "Wait for the current reply to finish before branching.")
            try:
                try:
                    branches.fork(_branch_root(user, name), body.get("index"), str(body.get("name") or ""))
                except branches.BranchError as err:
                    raise HTTPException(400, str(err))
            finally:
                slot.lock.release()
            return _branch_state(user, name, is_group)
        return await run_in_threadpool(work)

    @router.post("/api/branch/switch")
    async def branch_switch(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)

        def work():
            slot = _slot(st, user, name, is_group)
            if not slot.lock.acquire(blocking=False):
                raise HTTPException(409, "Wait for the current reply to finish before switching branches.")
            try:
                try:
                    branches.switch(_branch_root(user, name), str(body.get("id", "")))
                except branches.BranchError as err:
                    raise HTTPException(400, str(err))
            finally:
                slot.lock.release()
            return _branch_state(user, name, is_group)
        return await run_in_threadpool(work)

    @router.post("/api/branch/delete")
    async def branch_delete(request: Request):
        _csrf(request)
        user = require(request)
        body = _read_body(await request.json())
        name, is_group = _resolve_profile(st, str(body.get("character", "")), user)

        def work():
            slot = _slot(st, user, name, is_group)
            if not slot.lock.acquire(blocking=False):
                raise HTTPException(409, "Wait for the current reply to finish before deleting a branch.")
            try:
                try:
                    branches.delete(_branch_root(user, name), str(body.get("id", "")))
                except branches.BranchError as err:
                    raise HTTPException(400, str(err))
            finally:
                slot.lock.release()
            return _branch_state(user, name, is_group)
        return await run_in_threadpool(work)

    @router.get("/api/branches/tree")
    def branch_tree(request: Request, character: str):
        user = require(request)
        name, _ = _resolve_profile(st, character, user)
        return branches.tree(_branch_root(user, name))

    @router.get("/api/admin/branches/tree")
    def admin_branch_tree(request: Request, uid: int, character: str):
        # Read-only for admins: shows another account's branch tree and changes nothing.
        require(request, admin=True)
        target = st.store.get_user(uid)
        if target is None:
            raise HTTPException(404, "Unknown account.")
        name, _ = _resolve_profile(st, character, target)
        return {"account": target["username"], **branches.tree(_branch_root(target, name))}

    return router
