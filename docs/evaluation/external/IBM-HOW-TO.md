# IBM Small manual acquisition (historical instructions)

Both runs are complete. See [results](IBM-RESULTS.md). Do not repeat measurement.

Protocol SHA 57f3151cd8e25b41a794b40cafae1a3115ba2e5f

1. Sign into Kaggle and open [IBM Transactions for Anti Money Laundering](https://www.kaggle.com/datasets/ealtman2019/ibm-transactions-for-anti-money-laundering-aml/data).
   Check CDLA-Sharing-1.0 and any edition notices.
2. In the file explorer select HI-Small_Trans.csv and use its individual
   download icon. Repeat for LI-Small_Trans.csv. Save directly under
   scratch/ext2/. Avoid Download All, patterns, Medium and Large.
3. Compare file sizes with the listing, test any ZIP with unzip -t, and
   extract only the selected CSVs there. Record release version and SHA-256
   for each CSV with shasum -a 256. Confirm git ignores both paths.
4. Before measurement verify the positional header and timestamp precision.
   Apply ADR-0011 to each file independently using the offline signal kernel,
   with all history grouped by sender bank and account. An IBM file adapter
   and aggregate export now exist. Never rerun SynthAML for this.
