# PostgreSQL 数据库脚本

用根目录的 `compose.yaml` 部署时会自动执行。自己建库的话，按顺序执行：

1. `schema_pg.sql`：完整表结构
2. `init_data_pg.sql`：初始数据。默认管理员是 `admin` / `admin`，启动后请尽快改密码

`seed/ragent-seed.sh` 灌演示数据，可选。
