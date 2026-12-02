# Ver.0.5 draft
Ver.0.4の既存評価処理を維持し、研究用の項目別集計と欠損監査を追加。正式得点・ランクは出力しない。既存配点は暫定であり、実データ検証・GitHub反映は未実施。
実行: python -m unittest discover -v

0.6: CSV integrity audit only. Existing 0.5 draft rules unchanged. Run python audit_v06.py riders.csv lines.csv --out audit.csv. No verified pre-race provenance or final scoring.

0.7: A1/A2 descriptive decision-type counts and shares only. No predictive scoring. Shares use sum of four recorded counts, not race starts. Source snapshot unverified.

0.8: S級の決まり手構成比を集計。F1開催区分・発走前時点は実データでは未確認。正式採点なし。実行: python audit_s_class.py riders.csv
