#
# Copyright (c) 2026, Daily
#
# SPDX-License-Identifier: BSD-2-Clause
#

"""Register 1002 on the bench and answer every call, as a transfer target's peer."""

import asyncio

from baresip import Account, Config, Runtime, UserAgent


async def main() -> None:
    runtime = Runtime()
    await runtime.start(Config(net_interface="127.0.0.1"))
    account = Account(user="1002", password="bench1234", domain="127.0.0.1:15060")
    ua = await UserAgent.create(runtime, account)
    await ua.register()
    print("1002 ready", flush=True)
    tasks = set()

    async def handle(call) -> None:
        call.on(lambda event: print("event", event.event, flush=True))
        await call.answer()
        print("answered", call.peer, flush=True)

    def on_incoming(call) -> None:
        task = asyncio.get_running_loop().create_task(handle(call))
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    ua.on_incoming(on_incoming)
    await asyncio.Event().wait()


asyncio.run(main())
