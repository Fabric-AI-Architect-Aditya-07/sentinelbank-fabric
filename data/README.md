# Data

Raw datasets are **not** committed to this repository (file sizes exceed GitHub limits and the data is already published by its authors). Only small samples live in `data/sample/`.

## Sources

| Dataset | Kaggle page | Files used | Rows (approx.) |
|---|---|---|---|
| IBM Transactions for Anti Money Laundering (AML) — Erik Altman | `ealtman2019/ibm-transactions-for-anti-money-laundering-aml` | `HI-Small_Trans.csv`, `HI-Small_Patterns.txt`, `HI-Small_accounts.csv` | ~5M transactions, ~518K accounts |
| Synthetic Financial Datasets For Fraud Detection (PaySim) | `ealaxi/paysim1` | `PaySim.csv` | ~6.3M transactions |

Check each dataset's Kaggle page for its licence terms and cite the original authors when reusing.

## Local layout

```
data/
├─ raw/      # full downloads (git-ignored)
└─ sample/   # small, committed samples
```

## Samples

| File | How it was made |
|---|---|
| `aml_accounts_sample.csv` | 10,000 accounts randomly sampled from `HI-Small_accounts.csv` (`random_state=42`). Entity-type mix matches the full file. |
| `aml_trans_sample.csv` | All transactions where either side is an account in `aml_accounts_sample.csv`, so joins stay valid: 176,402 rows (3.5% of `HI-Small_Trans.csv`), 168 labelled as laundering. Rebuild with `python scripts/make_samples.py`. |
