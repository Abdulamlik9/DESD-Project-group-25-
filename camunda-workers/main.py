"""
Entry point: connects to the Camunda 8 SaaS cluster and runs the job workers.

The SDK reads the cluster address and credentials from environment variables.
Load them first in the same terminal:  source ./env.sh
"""

import asyncio
import os
import sys

from camunda_orchestration_sdk import CamundaAsyncClient

from workers import JOB_TYPES, register_workers


async def main() -> None:
    if not os.environ.get("CAMUNDA_REST_ADDRESS"):
        sys.exit("SaaS credentials not loaded. Run:  source ./env.sh")

    async with CamundaAsyncClient() as client:
        register_workers(client)
        print(f"Connected to {os.environ['CAMUNDA_REST_ADDRESS']}")
        print("Workers registered for job types:")
        for job_type in JOB_TYPES.values():
            print(f"  - {job_type}")
        print("Waiting for jobs... (Ctrl+C to stop)\n")
        await client.run_workers()


if __name__ == "__main__":
    asyncio.run(main())
