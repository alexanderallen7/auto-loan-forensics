"""Made-up loan files for tests. The layout is the SEC's; every value is invented."""
from __future__ import annotations

import io
import random
import zipfile

NS = "http://www.sec.gov/edgar/document/absee/autoloan/assetdata"


def record(i: int, rng: random.Random, **over) -> dict:
    rate = rng.choice([0.0499, 0.1125, 0.2130, 0.2799])
    amount = round(rng.uniform(8000, 52000), 2)
    begin = round(amount * rng.uniform(0.2, 0.98), 2)
    interest = round(begin * rate / 12, 2)
    principal = round(rng.uniform(50, 400), 2)
    row = {
        "assetTypeNumber": "Prime Auto", "assetNumber": f"0009999999 - {i:06d}",
        "reportingPeriodBeginningDate": "09-01-2026", "reportingPeriodEndingDate": "09-30-2026",
        "originatorName": "Sample Lender & Sons", "originationDate": f"{rng.randint(1, 12):02d}/2025",
        "originalLoanAmount": f"{amount:.2f}", "originalLoanTerm": rng.choice(["60", "72", "75"]),
        "loanMaturityDate": "05/2031", "originalInterestRatePercentage": f"{rate:.4f}",
        "interestCalculationTypeCode": "1", "originalInterestRateTypeCode": "1",
        "originalInterestOnlyTermNumber": "0", "originalFirstPaymentDate": "11/2025",
        "underwritingIndicator": "true", "gracePeriodNumber": "0", "paymentTypeCode": "2", "subvented": "0",
        "vehicleManufacturerName": rng.choice(["TOYOTA", "FORD", "CHRYSLER"]), "vehicleModelName": "Model X&Y",
        "vehicleNewUsedCode": rng.choice(["1", "2"]), "vehicleModelYear": "2021", "vehicleTypeCode": "1",
        "vehicleValueAmount": f"{amount * 0.9:.2f}", "vehicleValueSourceCode": "2",
        "obligorCreditScoreType": "Credit Bureau", "obligorCreditScore": str(rng.randint(420, 830)),
        "obligorIncomeVerificationLevelCode": "3", "obligorEmploymentVerificationCode": "2",
        "coObligorIndicator": rng.choice(["true", "false"]), "paymentToIncomePercentage": "0.1042",
        "obligorGeographicLocation": rng.choice(["AR", "TX", "TN"]), "assetAddedIndicator": "false",
        "remainingTermToMaturityNumber": "57", "reportingPeriodModificationIndicator": "false",
        "servicingAdvanceMethodCode": "3", "reportingPeriodBeginningLoanBalanceAmount": f"{begin:.2f}",
        "nextReportingPeriodPaymentAmountDue": "512.44", "reportingPeriodInterestRatePercentage": f"{rate:.4f}",
        "nextInterestRatePercentage": f"{rate:.4f}", "servicingFeePercentage": "0.0300",
        "otherServicerFeeRetainedByServicer": "0.00", "scheduledInterestAmount": f"{interest:.2f}",
        "scheduledPrincipalAmount": f"{principal:.2f}", "otherPrincipalAdjustmentAmount": "0.00",
        "reportingPeriodActualEndBalanceAmount": f"{begin - principal:.2f}",
        "reportingPeriodScheduledPaymentAmount": "512.44", "totalActualAmountPaid": f"{interest + principal:.2f}",
        "actualInterestCollectedAmount": f"{interest:.2f}", "actualPrincipalCollectedAmount": f"{principal:.2f}",
        "actualOtherCollectedAmount": "0.00", "interestPaidThroughDate": "09-22-2026",
        "currentDelinquencyStatus": str(rng.choice([0, 0, 0, 12, 44, 67])),
        "primaryLoanServicerName": "Sample Lender", "assetSubjectDemandIndicator": "false",
        "repossessedIndicator": "false",
    }
    row.update(over)
    return {k: v for k, v in row.items() if v is not None}


def loan_xml(rows: list[dict], prefix: str = "", pretty: bool = True) -> bytes:
    tag = f"{prefix}:" if prefix else ""
    xmlns = f'xmlns:{prefix}="{NS}"' if prefix else f'xmlns="{NS}"'
    gap = ("\n", "\n  ", "\n    ") if pretty else ("", "", "")
    out = [f'<?xml version="1.0" encoding="UTF-8"?>\n<!-- made up --><{tag}assetData {xmlns}>']
    for row in rows:
        out.append(f"{gap[1]}<{tag}assets>")
        for k, v in row.items():
            for one in (v if isinstance(v, list) else [v]):
                one = one.replace("&", "&amp;")
                out.append(f"{gap[2]}<{tag}{k}/>" if one == "" else f"{gap[2]}<{tag}{k}>{one}</{tag}{k}>")
        out.append(f"{gap[1]}</{tag}assets>")
    out.append(f"{gap[0]}</{tag}assetData>")
    return "".join(out).encode()


def zipped(files: dict[str, bytes], method: int = zipfile.ZIP_DEFLATED) -> bytes:
    mem = io.BytesIO()
    with zipfile.ZipFile(mem, "w", method) as z:
        for name, body in files.items():
            z.writestr(name, body)
    return mem.getvalue()
