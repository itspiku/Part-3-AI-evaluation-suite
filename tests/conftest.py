import asyncio

import pytest

from agent_evals.cases import load_cases
from agent_evals.cli import local_client
from agent_evals.reference.simulated import SimulatedAgent
from agent_evals.runner import Runner
from agent_evals.summary import load_summary


@pytest.fixture(scope="session")
def cases():
    return load_cases()


@pytest.fixture(scope="session")
def simulate(tmp_path_factory, cases):
    """Runs a scripted agent through the whole suite over the real HTTP contract.

    Scripted agents do the same thing every time, so each runs once and `as_tries` repeats its
    scores to stand in for the usual three tries plus three retries. The test of the reference
    answers does three real ones.
    """
    done = {}

    def run(fault, trials=1, as_tries=6, **options):
        key = (fault, trials, tuple(sorted(options.items())))
        if key not in done:
            folder = tmp_path_factory.mktemp(fault)

            async def go():
                client = local_client(SimulatedAgent(fault, cases, **options))
                try:
                    return await Runner(client, folder).run(cases, range(trials), fault)
                finally:
                    await client.close()

            trials_done = asyncio.run(go())
            summary = load_summary(folder)
            if trials == 1:
                for case in summary.cases.values():
                    case.scores *= as_tries
            done[key] = (summary, trials_done, folder)
        return done[key]

    return run
