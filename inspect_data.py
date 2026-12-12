import pandas as pd, os

from pathlib import Path
data_dir = str(Path(__file__).resolve().parent / 'data')
for f in sorted(os.listdir(data_dir)):
    if f.endswith('.csv'):
        df = pd.read_csv(f'{data_dir}/{f}')
        print(f'\n=== {f} ===')
        print(f'  Rows: {len(df)}, Columns: {list(df.columns)}')
        print(f'  dtypes: {dict(df.dtypes)}')
        if 'Date' in df.columns:
            dates = pd.to_datetime(df['Date'], errors='coerce')
            print(f'  Date range: {dates.min()} to {dates.max()}')
        if 'Issue Date' in df.columns:
            dates = pd.to_datetime(df['Issue Date'], errors='coerce')
            print(f'  Issue Date range: {dates.min()} to {dates.max()}')
        if 'URL' in df.columns:
            sample = df['URL'].iloc[0] if len(df) > 0 else 'N/A'
            print(f'  Sample URL: {sample}')
        print(df.head(2).to_string())
