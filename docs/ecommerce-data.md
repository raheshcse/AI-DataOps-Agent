# Ecommerce data: synthetic sample and the optional Olist dataset

The Ecommerce database `dataops_ecommerce_demo` has nine tables (`ecom_customers`, `ecom_geolocation`, `ecom_orders`,
`ecom_order_items`, `ecom_order_payments`, `ecom_order_reviews`, `ecom_products`, `ecom_sellers`, `ecom_category_translation`).
Their structure is defined once, in `app/db/ecommerce_schema.py`, exactly as the original importer created it: every column is
nullable and there are **no primary keys, foreign keys, indexes or constraints**. Any schema improvement must be proposed
separately as an explicit, versioned migration.

## 1. Default: SYNTHETIC sample data (no download)
`python -m scripts.db_setup --apply` creates the tables and loads about 340 invented rows (`app/ecommerce/synthetic.py`).
It is deterministic, tiny and clearly labelled: every key starts with `syn_`, text says "Synthetic", and nothing is copied
from Olist. It exists so a fresh clone can run the Ecommerce diagnostics and the Database Explorer. It is not realistic data and
says nothing about real shop behaviour.

## 2. Optional: the original Olist dataset
The Brazilian E-Commerce Public Dataset by Olist is **not included and never redistributed** by this project. Obtaining and
using it is your responsibility, under its licence.

* **Source:** <https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce>
* **Attribution:** data by Olist (Olist Store, Brazil), published on Kaggle.
* **Licence:** CC BY-NC-SA 4.0 (<https://creativecommons.org/licenses/by-nc-sa/4.0/>), as stated on the Kaggle page. Please
  confirm the current terms there.
  * **Non-commercial:** you may not use it for commercial purposes.
  * **ShareAlike:** if you adapt it and share the result, you must share under the same licence, with attribution.
  * Keep the CSV files out of this repository (`.gitignore` already excludes `docs/E-Commerce Dataset/`, `olist_data/`, `olist*.csv`).

Steps (you download the files yourself, after accepting Kaggle's terms):
```powershell
# 1. Download and unzip the dataset into a folder OUTSIDE the repository, for example D:\data\olist
# 2. Create the empty database (the tables are created by the importer):
python -m scripts.db_setup --apply --only ecommerce --ecommerce-data olist --olist-dir D:\data\olist
# 3. Validate, then import (the importer refuses if any ecom_* table already exists):
python -m scripts.import_olist_dataset --data-dir D:\data\olist --dry-run
python -m scripts.import_olist_dataset --data-dir D:\data\olist
```
If the database already holds the synthetic sample, importing Olist is refused (tables exist). Use a different, empty
database or drop and recreate it yourself, deliberately; this project never does that for you.
