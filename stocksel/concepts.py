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
    # capitalised software / internal-use software development: real capex that the PP&E tag
    # misses (e.g. ODDITY: $11.5M of $15.4M in FY2025). Added to capex for FCF.
    "capex_software": [
        ("us-gaap", "PaymentsToDevelopSoftware", "USD"),
        ("us-gaap", "PaymentsForSoftware", "USD"),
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
    # stock-based compensation (cash-flow add-back). Already expensed in net income, so it is
    # deducted only where owner earnings start from operating cash flow (which adds it back)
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
    # convertible / exchangeable notes are often tagged outside LongTermDebt (e.g. ODDITY's
    # $550M 0% exchangeable notes). Combined with the debt above via max(), not a sum, because
    # many filers report the same notes in both places.
    "convertible_debt": [
        ("us-gaap", "ConvertibleNotesPayable", "USD"),
        ("us-gaap", "ConvertibleLongTermNotesPayable", "USD"),
        ("us-gaap", "ConvertibleDebtNoncurrent", "USD"),
        ("us-gaap", "ConvertibleSeniorNotesNoncurrent", "USD"),
        ("us-gaap", "LongTermNotesPayable", "USD"),
        ("us-gaap", "SeniorNotes", "USD"),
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
    # long-term marketable debt securities: liquid treasury held beyond 12 months. Counted in
    # net cash for valuation (symmetric with the debt it often funds); never in ROIC.
    "long_term_investments": [
        ("us-gaap", "AvailableForSaleSecuritiesDebtSecuritiesNoncurrent", "USD"),
        ("us-gaap", "MarketableSecuritiesNoncurrent", "USD"),
        ("us-gaap", "HeldToMaturitySecuritiesNoncurrent", "USD"),
    ],
}

# Read only from companyfacts (candidates), never as frames: used for notes, not for scoring
ACQUISITIONS = [
    ("us-gaap", "PaymentsToAcquireBusinessesNetOfCashAcquired", "USD"),
    ("us-gaap", "PaymentsToAcquireBusinessesGross", "USD"),
]
EXTRA_INSTANT = {
    "lease_total": [("us-gaap", "OperatingLeaseLiability", "USD")],
    "lease_current": [("us-gaap", "OperatingLeaseLiabilityCurrent", "USD")],
    "lease_noncurrent": [("us-gaap", "OperatingLeaseLiabilityNoncurrent", "USD")],
    "customer_deposits": [
        ("us-gaap", "ContractWithCustomerLiabilityCurrent", "USD"),
        ("us-gaap", "ContractWithCustomerLiability", "USD"),
        ("us-gaap", "DeferredRevenueCurrent", "USD"),
        ("us-gaap", "CustomerDepositsCurrent", "USD"),
    ],
}
