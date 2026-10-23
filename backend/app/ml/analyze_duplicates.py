import pandas as pd
import numpy as np

def analyze_duplicates():
    df = pd.read_csv('backend/data/raw/Historical_Tropical_Storm_Tracks.csv')
    df['storm_id'] = df['YEAR'].astype(str) + '|' + df['BASIN'].astype(str) + '|' + df['BTID'].astype(str)
    
    time_clean = df['AD_TIME'].astype(str).str.replace('Z', '').str.zfill(4)
    hours = time_clean.str[:2].astype(int)
    minutes = time_clean.str[2:4].astype(int)
    iso_strs = (
        df['YEAR'].astype(str) + '-' +
        df['MONTH'].astype(str).str.zfill(2) + '-' +
        df['DAY'].astype(str).str.zfill(2) + 'T' +
        hours.astype(str).str.zfill(2) + ':' +
        minutes.astype(str).str.zfill(2) + ':00+00:00'
    )
    df['timestamp'] = pd.to_datetime(iso_strs, utc=True)
    
    dup_mask = df.duplicated(subset=['storm_id', 'timestamp'], keep=False)
    dup_rows = df[dup_mask]
    num_dup_rows = len(dup_rows)
    dup_groups = df.groupby(['storm_id', 'timestamp']).size()
    multi_dup_groups = dup_groups[dup_groups > 1]
    
    print(f"Total duplicate rows: {num_dup_rows}")
    print(f"Total duplicate (storm_id, timestamp) timestamps: {len(multi_dup_groups)}")
    
    # Are the duplicate rows exact identicals, or do they differ in LAT, LONG, WIND, PRESSURE, FID, Shape_Leng?
    exact_duplicates = df.duplicated(subset=['storm_id', 'timestamp', 'LAT', 'LONG', 'WIND_KTS', 'PRESSURE'], keep=False)
    print(f"Exact data duplicates (identical lat/lon/wind/pressure): {exact_duplicates.sum()}")
    
    # For rows with different lat/lon/wind/pressure for the same (storm_id, timestamp):
    different_duplicates = dup_rows[~exact_duplicates[dup_mask]]
    print(f"Different data duplicates: {len(different_duplicates)}")
    
    if len(different_duplicates) > 0:
        diff_groups = different_duplicates.groupby(['storm_id', 'timestamp'])
        print(f"Number of groups with conflicting values: {len(diff_groups)}")
        for (sid, ts), group in list(diff_groups)[:10]:
            print(f"\nGroup {sid} @ {ts}:")
            print(group[['FID', 'NAME', 'LAT', 'LONG', 'WIND_KTS', 'PRESSURE', 'Shape_Leng']].to_string())

if __name__ == '__main__':
    analyze_duplicates()
