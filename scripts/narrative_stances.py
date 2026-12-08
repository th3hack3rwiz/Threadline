"""Judge, for the stored claims of an investigation, whether each narrative asserts or questions its decisive claims
(claims.narrative_stance) without re-running the claims step. Usage: uv run python scripts/narrative_stances.py <inv_id>"""
import sys
from collections import Counter

from socmint.analysis.claims import judge_narrative_stances
from socmint.db import connect
from socmint.llm import LLMGateway


def main(inv_id: int) -> None:
    conn = connect()
    llm = LLMGateway(inv_id, allow_llm=True, conn=conn)
    out = judge_narrative_stances(conn, inv_id, llm)
    print(f"investigation {inv_id}: {len(out)} claims judged {dict(Counter(out.values()))}; "
          f"AI calls {llm.successes}, cached {llm.cache_hits}, failed {llm.failures}")


if __name__ == "__main__":
    main(int(sys.argv[1]))
