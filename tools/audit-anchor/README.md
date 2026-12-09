# audit-anchor（P-13：稽核鏈外部錨定）

`audit.verify_chain()` 只能證明鏈「內部一致」。能寫 DB 的人若刪掉最新幾列、或從被改的那一列起整段重算雜湊，`verify_chain()` 仍回 OK。
唯一能偵測的做法是把「head hash + 筆數」存到資料庫**之外**（工單、簽章郵件、另一台主機的 git、WORM 儲存）。本工具只做唯讀 SELECT，不改 schema。

```bash
python3 tools/audit-anchor/export_head.py --psql "sudo -n docker exec -i oe-full-db.openelis.org-1 psql -X -U admin" --out head_v1.json
python3 tools/audit-anchor/export_head.py --psql "..." --compare head_v1.json    # 日後比對：exit 0 = 舊 head 仍在鏈上
```

建議頻率：每日一次，把輸出存到 DB 管理者無法修改之處。`--out` 檔名請含版本號，已存在的檔案不會被覆寫。
