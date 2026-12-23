# Compliance, reporting and risk

This describes what the system does. It is not legal advice and not a statement that a bank using it meets the law.

## Customers (KYC)

A new customer is `UNVERIFIED`. Nothing in the system changes that by itself:

1. The name is screened against the watch lists, together with the beneficial owners of a company.
2. An analyst completes the checklist and proposes a risk class. The system calculates the lowest class the facts allow (politically exposed person, country, industry); the analyst can only choose the same or a higher one.
3. A second person decides.

The database refuses the status `VERIFIED` without an approved and complete review, a finished screening and a decision by the person named. Products for verified customers are refused until then. When a review expires, the customer loses the status at the end of the day.

The watch lists contain invented names. A bank needs the EU, UN and national lists from a provider, with daily updates.

## Transactions (AML)

| Rule | Severity |
|---|---|
| Possible match with a sanctions list (the payment is held) | critical |
| Three or more payments just below EUR 15,000 in one day | high |
| Beneficiary in a high-risk country | high |
| Amount far above the customer's income or turnover | medium |
| Large payment by a high-risk customer | medium |
| Cross-border payment from EUR 15,000 | low |

An analyst examines the alert and closes it. Only the head of compliance can record it as reported to GIIF; the system assigns the reference, the report itself is sent outside of it. The rules are a starting point; thresholds have to follow the bank's own risk assessment.

## Reports

| Authority | Reports |
|---|---|
| KNF | FINREP balance sheet and profit and loss, COREP own funds |
| EBA | COREP liquidity and large exposures, FINREP non-performing exposures, payment fraud statistics |
| NBP | monetary statistics, payment statistics, required reserve |
| BFG | covered deposits |
| GIIF | transactions above EUR 15,000 |

A report is generated from the ledger, checked by validation rules, approved by a second person and marked as filed. It contains the main data points, not every cell of the official templates. **The files for the authorities are not produced:** XBRL-CSV, SIS and the GIIF format need converters certified against the current taxonomy. A bank supervised directly by the ECB would report the same COREP and FINREP data through KNF; there is no separate ECB format here.

## Data protection (GDPR)

Requests for access, correction, erasure, portability and objection have a deadline and a history. Access produces all data of the customer. Erasure is refused while the relationship or a statutory retention period lasts, and then removes personal data while the anonymous ledger entries remain.

## PSD2, PSD3 and PSR

Strong authentication and consents exist; [SECURITY](SECURITY.md) lists what is missing. PSD3 and PSR are treated as not yet applicable. The system prepares for them where that is useful in any case (consent dashboard, fraud statistics), and the final texts have to be checked before anything is claimed.

## Credit decisions

The scorecard `BP-SCORE 1.0` gives points for income, debt service, collateral, history and, for companies, financial ratios. It lists every factor with its points and every criterion that is not met. The result is a recommendation. The loan comes into existence only through the decision of people whose limits cover the amount, and the applicant's right to a human review (GDPR art. 22) is met by design. The PD values are assumptions, not estimates from a real portfolio.

## Risk figures

| Figure | Method | Simplification |
|---|---|---|
| Expected credit loss | IFRS 9: PD × LGD × EAD, 12 months in stage 1, lifetime in stages 2 and 3. Stage 2 above 30 days past due or when the PD has tripled; stage 3 from 90 days | one economic scenario; LGD per product and collateral |
| VaR | historical simulation over 250 days, 95 to 99%; expected shortfall and a parametric check | longer horizons scaled with the square root of time |
| Stress tests | six standard scenarios and own ones: rates, currency, PD, property and share prices, outflows | effects are added, no management action |
| Interest rate risk | repricing gap, change of economic value (EVE) and interest income (NII) | non-maturity deposits by assumption |
| Capital | standardised credit risk, currency risk, 12% of income for operational risk | fewer classes than the CRR, no credit risk mitigation beyond mortgages |
| LCR, NSFR | standard outflow, inflow and stability factors | fewer categories than the regulation |
| Concentration | single customers against own funds, industries, Herfindahl index | |
| Portfolio loss (R) | one-factor simulation with the correlations of the CRR, compared with the regulatory formula | fixed LGD |

In the synthetic data one limit is deliberately exceeded: the economic value falls by about 21% of own funds when rates rise by 200 basis points, against a limit of 15%. It shows how a breach appears in the dashboards.
