#!/usr/bin/env bash
# Tail the vllm-node container logs.
exec docker logs -f --tail 200 vllm-node
