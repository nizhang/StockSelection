"""XBRL concepts used by the screen. Within each key, earlier tags win
(companies switch tags over the years, so we fall back per company-year)."""

# Annual duration facts -> SEC frames period "CY{year}"
DURATION = {
    "revenue": [
        ("us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax", "USD"),
        ("us-gaap", "Revenues", "USD"),
        ("us-gaap", "SalesRevenueNet", "USD"),
        ("us-gaap", "RevenueFromContractWithCustomerIncludingAssessedTax", "USD"),
        ("us-gaap", "SalesRevenueGoodsNet", "USD"),
    ],
    "cost_of_revenue": [
        ("us-gaap", "CostOfRevenue", "USD"),
        ("us-gaap", "CostOfGoodsAndServicesSold", "USD"),
        ("us-gaap", "CostOfGoodsSold", "USD"),
    ],
    "gross_profit": [("us-gaap", "GrossProfit", "USD")],
    "operating_income": [("us-gaap", "OperatingIncomeLoss", "USD")],
    "net_income": [
        ("us-gaap", "NetIncomeLoss", "USD"),
        ("us-gaap", "ProfitLoss", "USD"),
    ],
    "pretax_income": [
        ("us-gaap", "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest", "USD"),
        ("us-gaap", "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments", "USD"),
    ],
    "income_tax": [("us-gaap", "IncomeTaxExpenseBenefit", "USD")],
    "cfo": [
        ("us-gaap", "NetCashProvidedByUsedInOperatingActivities", "USD"),
        ("us-gaap", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations", "USD"),
    ],
    "capex": [
        ("us-gaap", "PaymentsToAcquirePropertyPlantAndEquipment", "USD"),
        ("us-gaap", "PaymentsToAcquireProductiveAssets", "USD"),
    ],
    "dna": [
        ("us-gaap", "DepreciationDepletionAndAmortization", "USD"),
        ("us-gaap", "DepreciationAmortizationAndAccretionNet", "USD"),
        ("us-gaap", "DepreciationAndAmortization", "USD"),
        ("us-gaap", "Depreciation", "USD"),
    ],
    "diluted_shares": [
        ("us-gaap", "WeightedAverageNumberOfDilutedSharesOutstanding", "shares"),
        ("us-gaap", "WeightedAverageNumberOfSharesOutstandingBasic", "shares"),
    ],
    "buybacks": [("us-gaap", "PaymentsForRepurchaseOfCommonStock", "USD")],
    # stock-based compensation (cash-flow add-back): a real cost, deducted from owner earnings
    "sbc": [
        ("us-gaap", "ShareBasedCompensation", "USD"),
        ("us-gaap", "AllocatedShareBasedCompensationExpense", "USD"),
        ("us-gaap", "RestrictedStockExpense", "USD"),
        ("us-gaap", "StockIssuedDuringPeriodValueShareBasedCompensation", "USD"),
    ],
    # cash dividends paid (regular + special): shareholder yield for cash-distributing companies
    "dividends_paid": [
        ("us-gaap", "PaymentsOfDividendsCommonStock", "USD"),
        ("us-gaap", "PaymentsOfDividends", "USD"),
    ],
}

# Balance-sheet (instant) facts -> frames "CY{year}Q{q}I", matched to fiscal year end
INSTANT = {
    "equity": [
        ("us-gaap", "StockholdersEquity", "USD"),
        ("us-gaap", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest", "USD"),
    ],
    "debt_total": [("us-gaap", "LongTermDebt", "USD")],  # includes current portion
    "debt_noncurrent": [
        ("us-gaap", "LongTermDebtNoncurrent", "USD"),
        ("us-gaap", "LongTermDebtAndCapitalLeaseObligations", "USD"),
    ],
    "debt_current": [
        ("us-gaap", "LongTermDebtCurrent", "USD"),
        ("us-gaap", "LongTermDebtAndCapitalLeaseObligationsCurrent", "USD"),
    ],
    "short_term_debt": [
        ("us-gaap", "ShortTermBorrowings", "USD"),
        ("us-gaap", "CommercialPaper", "USD"),
    ],
    "cash": [
        ("us-gaap", "CashAndCashEquivalentsAtCarryingValue", "USD"),
        ("us-gaap", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", "USD"),
    ],
    # current (short-term) investments: added to cash for valuation (net cash), not for ROIC
    "short_term_investments": [
        ("us-gaap", "ShortTermInvestments", "USD"),
        ("us-gaap", "AvailableForSaleSecuritiesDebtSecuritiesCurrent", "USD"),
        ("us-gaap", "MarketableSecuritiesCurrent", "USD"),
    ],
}
