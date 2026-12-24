# PostgreSQL 数据库脚本

新建数据库后，按顺序执行：

1. `schema_pg.sql`：完整表结构
2. `init_data_pg.sql`：初始数据。默认管理员是 `admin` / `admin`，启动后请尽快改密码

`seed/ragent-seed.sh` 灌演示数据，可选。

系统还没上线，不留升级脚本：表结构有改动时直接改上面两个文件，开发用的库删掉重建。
