import asyncio

from services.api.sms_egress import HOST, PORT, READ_LIMIT, serve_request


def test_sms_egress_forwards_only_the_pinned_endpoint() -> None:
    async def verify() -> None:
        opened = []

        async def upstream(reader, writer):
            writer.write((await reader.readexactly(4))[::-1])
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        source = await asyncio.start_server(upstream, "127.0.0.1", 0)
        async with source:
            upstream_port = source.sockets[0].getsockname()[1]

            async def connect(host, port):
                opened.append((host, port))
                return await asyncio.open_connection("127.0.0.1", upstream_port)

            limit = asyncio.Semaphore(1)

            async def serve(reader, writer):
                await serve_request(reader, writer, limit, connect=connect)

            proxy = await asyncio.start_server(serve, "127.0.0.1", 0, limit=READ_LIMIT)
            async with proxy:
                address = proxy.sockets[0].getsockname()[1]

                async def request(line):
                    reader, writer = await asyncio.open_connection("127.0.0.1", address)
                    writer.write(line + b"\r\n\r\n")
                    await writer.drain()
                    return reader, writer, await reader.readuntil(b"\r\n\r\n")

                for line in (
                    b"CONNECT other.example:443 HTTP/1.1",
                    b"CONNECT rest.payamak-panel.com:80 HTTP/1.1",
                    b"GET http://rest.payamak-panel.com/ HTTP/1.1",
                ):
                    async with asyncio.timeout(3):
                        _, writer, response = await request(line)
                        assert b"403 Forbidden" in response
                        writer.close()
                        await writer.wait_closed()
                assert not opened

                async with asyncio.timeout(3):
                    reader, writer, response = await request(
                        f"CONNECT {HOST}:{PORT} HTTP/1.1".encode()
                    )
                    assert b"200 Connection Established" in response
                    writer.write(b"data")
                    await writer.drain()
                    assert await reader.readexactly(4) == b"atad"
                    writer.close()
                    await writer.wait_closed()
                assert opened == [(HOST, PORT)]

    asyncio.run(verify())
