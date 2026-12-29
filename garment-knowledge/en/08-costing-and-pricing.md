# 08 — Costing & Pricing

> End-to-end garment development, stage 8 of 8. A garment costing sheet totals
> six line items (fabric, trims, labour, overhead, profit margin, wastage) and
> resolves to an FOB price. Fabric usually consumes 40–70% of the total; labour
> (CM/CMT) consumes 15–35%.

## 8.1 The cost components

| Component | What it is | Typical share |
|-----------|------------|---------------|
| **Fabric cost** | Shell + lining + interlining (consumption × price × (1 + wastage)) | 50–70% (basic styles) |
| **Trim cost** | Buttons, zips, thread, labels, elastic, drawcords | 3–5% |
| **CM / CMT** | Labour: cutting, sewing, finishing (Cut-Make-Trim) | 15–25% |
| **Embellishment** | Embroidery, printing, washing, special finishes | 0–15% (variable) |
| **Packaging** | Polybag, hangtag, carton | small |
| **Overhead** | Rent, utilities, depreciation, admin, selling expenses | 8–15% of total, or 15–35% of CM |
| **Profit margin** | Factory margin | 6–15% |
| **Wastage / rejection** | Cutting waste + rejection allowance | 3–10% |

## 8.2 Key pricing models

- **CM (Cut and Make)** — factory supplies only labour; buyer supplies fabric
  and trims. Quoted per piece.
- **CMT (Cut, Make, Trim)** — adds trimming (thread trimming, inspection,
  finishing) but still excludes fabric and accessories.
- **FOB (Free On Board)** — factory supplies fabric, trims, and labour, then
  ships to the buyer's nominated port. FOB absorbs fabric, trim, and CM into a
  single per-piece price. FOB typically runs **2.5–4× the CMT cost**.

## 8.3 Fabric cost

```
Fabric cost = Consumption (m or kg) × Price per unit (USD/m or USD/kg) × (1 + wastage %)
```

- **Consumption** comes from the marker plan: total panel area ÷ fabric width,
  adjusted for marker efficiency and wastage. Ask the pattern maker for marker
  consumption in metres per garment.
- **Rough consumption by garment:** T-shirt 0.8–1.2 m; shirt 1.5–1.8 m; dress
  2.0–3.0 m; trousers 1.3–1.6 m; jacket 2.0–2.8 m.
- **Wastage:** 3–8% for wovens, 5–10% for knits (some factories price 10–15%
  for cutting waste). Marker efficiency on a 60" woven lay is usually 80–88%;
  below 78% signals poor marker planning.
- Fabric share by category: woven shirts/trousers 40–55% of FOB; knit garments
  50–65% (knit sold by weight, more expensive per unit area); children's wear
  30–40% (smaller panels, higher trim counts).

## 8.4 Labour cost (CM) via SMV

Labour is priced using **Standard Minute Value (SMV)** — the standard minutes to
make the garment — and line efficiency:

```
CM = (SMV × Factory cost per minute) / Target line efficiency %
```

- **Labour cost per minute** = monthly operator salary ÷ total productive minutes
  in the month (at 100% efficiency).
- **Cutting cost** = (SAM of cutting × minute cost) ÷ cutting efficiency.
- **Production (CMT) cost** = sewing cost + cutting cost + trimming cost.
- **Labor Minute Value (LMV)** = total factory monthly wage bill ÷ total
  productive minutes per month — the standard unit behind CM pricing.

Example: SMV 14 min, minute cost $0.05, efficiency 60% →
CM = (14 × $0.05) / 0.60 = **$1.17/pc**.

## 8.5 The FOB formula

```
FOB = (Fabric + Trims + CM) × (1 + Overhead %) × (1 + Profit %) + Testing/Certification fees
```

**Worked example (basic woven shirt):**
- Fabric: $1.32 (0.60 m × $2.20/m)
- Trims: $0.18
- CM: $2.10
- Subtotal: $3.60
- Overhead (15% of CM): $0.32 → $3.92
- Profit (6%): $0.24 → **FOB $4.16**

**Worked example (knit polo, per piece):**
- Shell fabric (220 GSM, 0.20 kg × $6.50/kg + 5% wastage): $1.365
- Collar & cuff set: $0.25
- Trims & accessories: $0.35
- Embroidery: $0.20; Enzyme wash: $0.15
- Sewing CM (SMV 14, $0.05/min, 60%): $1.167
- Testing & commercial: $0.08
- Subtotal: $3.562; Profit 10%: $0.356 → **FOB $3.92/pc** ($47.02/dozen)

## 8.6 Full unit cost (landed)

For a complete picture, add freight, duty, QC, and amortised sampling:

```
Unit Cost = Fabric + Trims + CMT + Freight + Import Duty + QC + Packaging + (Sampling Costs ÷ Units)
```

- Sea freight Asia→US: ~$0.50–$2.00/unit (air freight 3–5× more).
- US import duty: typically 12–32% of FOB depending on fibre and garment type.
- **Volume matters:** the same garment might cost $18.50 at 200 units and $11.80
  at 1,000 units — a ~36% difference. At low volume, CMT is higher (less volume
  efficiency), freight per unit is higher (less shipment density), and fabric
  MOQ premiums apply.

## 8.7 Costing checklist

1. Get marker consumption from the pattern maker (m or kg per garment).
2. Multiply by fabric price; add wastage (3–10%).
3. Add trims, embellishment, washing, packaging.
4. Calculate CM from SMV, minute cost, and target efficiency.
5. Add overhead, testing/commercial charges (banking/LC ~1.5–2%).
6. Apply factory profit margin (8–15%) → FOB.
7. Add freight, duty, QC, and sampling amortisation for landed unit cost.
8. Re-price at different volumes (200 / 500 / 1,000 units) before quoting.

## Sources

- Apex Fashion Lab — Garment Production Costing: Fabric 60-70%, CMT Rates &
  Pricing Formulas (https://www.apexfashionlab.com/glossary/production-costing)
- TextileTuts — Costing Sheet For Garments: Fabric, Trims, Labor
  (https://textiletuts.com/costing-sheet-for-garments-fabric-trims-labor/)
- AIOC / Zenvic — Garment Costing guide
  (https://www.zenivic.com/guides/garment-costing-how-to-calculate-garment-cost-step-by-step)
- Topology Apparel — What Is Unit Cost in Clothing? How to Calculate It
  (https://topologyclothing.com/blogs/news/unit-cost-clothing-brand)
- VidyaMitra / e-PG Pathshala — Apparel Merchandising Unit 6: Garment costing
  and pricing methods (PDF)
  (https://vidyamitra.inflibnet.ac.in/data-server/eacharya-documents/56b0853a8ae36ca7bfe81449_INFIEP_79/52/ET/79-52-ET-V1-S1__unit_6.pdf)
