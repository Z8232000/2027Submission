"""SWE-bench pilot with a repository overview before the first model call."""

import json
import os

from minisweagent.run.benchmarks import swebench
from minisweagent.run.benchmarks.utils.common import ProgressTrackingAgent

HINT = (
    "Use repo_graph when it answers a concrete question during this repair. "
    "If you have found a method but need to know its callers, query static_calls with direction=incoming. "
    "If you have reproduced the bug but need to know which branch ran, capture a trace with "
    "DynamicAnalyzer and query execution_coverage."
)


class OverviewAgent(ProgressTrackingAgent):
    def step(self):
        if self.n_calls == 0:
            query = {"target": ".", "view": "repository_overview"}
            output = self.env.execute({"repo_graph": json.dumps(query)})
            if output["returncode"] != 0:
                raise RuntimeError(output["output"])
            image = output["image_message"]
            image["extra"] = {"provided_by": "framework", "query": query, **output["extra"]}
            self.add_messages(image)
            mode = os.environ["GRAPH_PILOT_MODE"]
            if mode != "overview":
                hint = HINT
                if mode == "required":
                    hint += " Before submitting, successfully query at least one local graph other than repository_overview."
                self.add_messages(self.model.format_message(role="user", content=hint))
        return super().step()


if __name__ == "__main__":
    swebench.ProgressTrackingAgent = OverviewAgent
    swebench.app()
