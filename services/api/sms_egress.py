"""Private HTTPS tunnel to the single MeliPayamak API host."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Final

HOST: Final = "rest.payamak-panel.com"
PORT: Final = 443
TUNNEL: Final = f"CONNECT {HOST}:{PORT} ".encode("ascii")
READ_LIMIT: Final = 8192
TRANSFER_LIMIT: Final = 131_072
CONNECT_TIMEOUT: Final = 5
LIFETIME: Final = 15
MAX_CLIENTS: Final = 8

type Connector = Callable[[str, int], Awaitable[tuple[asyncio.StreamReader, asyncio.StreamWriter]]]


async def _close(writer: asyncio.StreamWriter) -> None:
    writer.close()
    try:
        async with asyncio.timeout(1):
            await writer.wait_closed()
    except (OSError, TimeoutError):
        pass


async def _reply(writer: asyncio.StreamWriter, status: bytes) -> None:
    writer.write(b"HTTP/1.1 " + status + b"\r\nContent-Length: 0\r\n\r\n")
    await writer.drain()


async def _copy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    remaining = TRANSFER_LIMIT
    while block := await reader.read(READ_LIMIT):
        if len(block) > remaining:
            raise OSError("Tunnel byte limit")
        remaining -= len(block)
        writer.write(block)
        await writer.drain()
    if writer.can_write_eof():
        writer.write_eof()


async def serve_request(
    client: asyncio.StreamReader,
    reply: asyncio.StreamWriter,
    limit: asyncio.Semaphore,
    *,
    connect: Connector = asyncio.open_connection,
) -> None:
    try:
        async with asyncio.timeout(LIFETIME):
            if limit.locked():
                await _reply(reply, b"503 Service Unavailable")
                return
            async with limit:
                async with asyncio.timeout(CONNECT_TIMEOUT):
                    headers = await client.readuntil(b"\r\n\r\n")
                first = headers.split(b"\r\n", 1)[0]
                if first not in (TUNNEL + b"HTTP/1.0", TUNNEL + b"HTTP/1.1"):
                    await _reply(reply, b"403 Forbidden")
                    return
                try:
                    async with asyncio.timeout(CONNECT_TIMEOUT):
                        remote, forward = await connect(HOST, PORT)
                except (OSError, TimeoutError):
                    await _reply(reply, b"502 Bad Gateway")
                    return
                try:
                    await _reply(reply, b"200 Connection Established")
                    async with asyncio.TaskGroup() as group:
                        group.create_task(_copy(client, forward))
                        group.create_task(_copy(remote, reply))
                except* OSError:
                    pass
                finally:
                    await _close(forward)
    except (OSError, TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        pass
    finally:
        await _close(reply)


async def main() -> None:
    limit = asyncio.Semaphore(MAX_CLIENTS)

    async def accept(client: asyncio.StreamReader, reply: asyncio.StreamWriter) -> None:
        await serve_request(client, reply, limit)

    server = await asyncio.start_server(accept, "sms-egress-private", 8055, limit=READ_LIMIT)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
