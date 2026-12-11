# G0-D preflight

Prepare the read-only Windows terminal and a demo account designated by the owner after G0-E approval. Verify architecture, supported Python and MetaTrader5 package compatibility, official package origins and the Windows Time reference. Record the observed terminal build and asset alias without including account credentials in outputs.

The owner enters the investor password directly on the VM. Store it via the designated Windows credential path. Before enabling data exchange, validate the bridge identity, approved MT5 peer and direction, dedicated HTTPS endpoint, deny rules for other peers, and a fail-closed restart. Review the intended permissions without connecting to a non-demo account. Keep the existing management links separate from application traffic.

For SPEC-001, CX-028 verifies the investor and demo state through read-only metadata and observability. Trading submission and trading check methods remain prohibited before P9, including negative tests. The AST guard remains mandatory.

For SPEC-002, G0-E validates only Parquet publication and rollback under storage pressure, transaction outbox, time conversion and mock terminal behavior. Real pip and contract validation, broker time and candles, continuous Tick capture, and order behavior require their own gates and evidence.

After approval of G0-E, run read-only CX-028 and collect the G0-D evidence before any gate transition. The owner's conditional permission to record applies only after the security and gate prerequisites for recording are met. Preserve an explicit checkpoint and gap record before enabling recorder recovery.
