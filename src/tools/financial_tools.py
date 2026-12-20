from datetime import date
import re
from src.data_engine import DataEngine

QUERY_MAP = {
    "revenue": "营业收入",
    "operating cash flow": "经营活动产生的现金流量净额",
    "accounts receivable": "应收账款",
    "receivables": "应收账款",
    "inventory": "存货",
    "cost of sales": "营业成本",
    "net profit": "净利润",
    "total assets": "资产总计",
    "consolidated": "合并",
    "cash flow": "现金流量",
    "gross margin": "毛利率",
    "growth": "增长",
    "decline": "下降",
}

def translate_query(query):
    result = query.lower()
    for term in sorted(QUERY_MAP, key=len, reverse=True):
        result = re.sub(
            r"\b" + re.escape(term) + r"\b",
            QUERY_MAP[term],
            result
        )
    return result


class FinancialTools:
    def __init__(self, db_path="data/processed/research.db"):
        self.engine = DataEngine(db_path)

    def search_filings(
        self, company, as_of_date, year=None, kind=None
    ):
        return self.engine.search_filings(
            company, as_of_date, year, kind
        )

    def retrieve_evidence(
        self, company, query, as_of_date,
        top_k=5, semantic=False, scope=None,
        year=None, kind=None, metric=None
    ):
        if scope not in (None, "consolidated"):
            raise ValueError("Unsupported reporting scope")

        filings = self.search_filings(
            company, as_of_date, year, kind
        )

        filing_ids = [row["id"] for row in filings]

        return self.engine.retrieve_evidence(
            query=translate_query(query),
            filing_ids=filing_ids,
            as_of_date=as_of_date,
            top_k=top_k,
            semantic=semantic,
            scope=scope,
            metric=metric
        )

    def get_financial_series(
        self, company, metric, as_of_date,
        scope="consolidated"
    ):
        return self.engine.get_financial_series(
            company, metric, as_of_date, scope
        )

    def compare_disclosures(
        self, id1, id2, as_of_date
    ):
        return self.engine.compare_disclosures(
            id1, id2, as_of_date
        )


    def calculate_ratios(
        self, previous, current, threshold=0.20
    ):
        from src.data_engine import calculate_ratios

        return calculate_ratios(
            previous, current, threshold
        )


    def retrieve_for_agent(
        self, company, query, as_of_date,
        top_k=5, year=None, kind=None, metric=None
    ):
        """Recommended retrieval entry point for research agents."""
        date.fromisoformat(as_of_date)

        if not isinstance(query, str) or not query.strip():
            raise ValueError("Query must not be empty")

        if type(top_k) is not int or not 1 <= top_k <= 50:
            raise ValueError("top_k must be between 1 and 50")

        return self.retrieve_evidence(
            company=company,
            query=query,
            as_of_date=as_of_date,
            top_k=top_k,
            semantic=True,
            scope="consolidated" if metric else None,
            year=year,
            kind=kind,
            metric=metric,
        )

    def close(self):
        self.engine.db.close()
