# Scoring pipeline Ver.0.96

Ver.0.95を引き継ぎ、A級チャレンジ1モデル + A級F1 3モデル + S級F1 3モデルの
統合呼び出し口 `integration_v096.py` を追加しました。

## 実行
```bash
python -m unittest discover -s . -p 'test_*.py'
```

## 注意
- 既存の各評価関数を統合するオーケストレーション版です。
- 配点資料で未確定の相方・ライン・バンク・レース区分の条件は推測しません。
- `known_points_only` は確認できた点数の小計であり、総合得点ではありません。
- `score` / `rank` は常に `None`、`final_score_allowed` は `False` です。
- 本版は研究・検証用であり、実レースの予測精度や投票判断を保証しません。
