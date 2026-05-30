from __future__ import annotations

from aiogram import Router

from . import admin, auth, student, worker

router = Router(name="root")
router.include_router(auth.router)
router.include_router(student.router)
router.include_router(worker.router)
router.include_router(admin.router)

