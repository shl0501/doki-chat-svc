# Valid dialogue control and unexercised no-read case

Frozen Chat dddcd94a / API 9a50d3f. The fully reading control passed: 503 public frames, exactly one accepted attempt, canonical READY/dialogue hash/turn1, terminal wire4=database4, lease released. No backpressure claim applies to the reading control.

The corrected no-read case is **NOT_EXERCISED**, not a pass. All canonical/provider/admission/API-observer/server-closure checks were true while the client remained held, but pause_writing=0, blocked_send_count=0, maximum send wait0.118ms. Valid500-character output did not saturate the requested4096-byte socket buffers/16384-byte asyncio high-water threshold. Requested sizes are artificial and effective kernel sizes were not recorded in this version.

Both fixtures exited all owned processes, archived successfully, and removed their containers. Trickle was held pending genuine blocking evidence. The earlier invalid8000-character failure remains preserved separately. Compressed raw JSON is lossless and hashes refer to decompressed originals.
