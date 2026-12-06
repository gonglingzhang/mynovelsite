============================《本地修改，上传至git，web从git下载==================
settings.py中
DEBUG = True  # 本地测试使用True，生产环境请改为False，并在ALLOWED_HOSTS中添加域名或IP地址
# DEBUG = False  # 本地测试使用True，生产环境请改为False，并在ALLOWED_HOSTS中添加域名或IP地址


本地上传修改文件至github：
git add .
git commit -m "恢复django原生wsgi，修改PA平台wsgi文件"
git push origin master


PA进入python虚拟venv环境：
source /home/gonglingzhang/venv/bin/activate
退出：
deactivate

PA下载github的文件：
git pull origin master

PA:
复制静态文件到staticfiles中
(venv) 03:11 ~/mynovelsite (master)$ python manage.py collectstatic



最好每次都运行一次：

python manage.py makemigrations
python manage.py migrate

保证数据库模型一致
============================本地修改，上传至git，web从git下载》==================



==========================《网站登录使用===========================

网站登录界面：
https://gonglingzhang.pythonanywhere.com/auth/register

后台管理员：
https://gonglingzhang.pythonanywhere.com/admin
359490457@qq.com
gonglingzhang
P@ssw0rd

==========================网站登录使用》===========================


========================《网站免费运行一个月=====================

网站需要一个月点一下 ”Run until 1month from today “，免费续一个月使用。
https://www.pythonanywhere.com/user/gonglingzhang/webapps/#tab_id_gonglingzhang_pythonanywhere_com
邮箱：qq邮箱
账号密码：名字拼音 	复姓@

邮箱验证功能：
https://onboarding.brevo.com/account/register

========================网站免费运行一个月》=====================



=================================《爬取小说=========================

爬虫自动抓取小说：（脚本目录：mynovelsite\novel_content\management\commands\）
pythonanywhere网站可能无法抓取，可以把sqlite3下载到本地，抓取完毕后再传上去。
绍宋：
首次抓取执行命令：
python manage.py import_shuqidao_shaosong --novel-id 7236 --author "榴弹怕水" 
非首次抓取执行命令，强制覆盖：
python manage.py import_shuqidao_shaosong --novel-id 7236 --author "榴弹怕水" --force
蛊真人：
python manage.py import_washai_guzhenren --novel-id 1262260513468560605  --sleep 10



db.sqlite3文件错误修复：
在你 Windows 本地打开 CMD（或 PowerShell），进入 django 项目目录，执行：
python -c "
import sqlite3
src = sqlite3.connect('db.sqlite3')
dst = sqlite3.connect('db_fixed.sqlite3')
src.backup(dst)
dst.close()
src.close()
print('done')
"

第二步：验证修好了：
python -c "
import sqlite3
conn = sqlite3.connect('db_fixed.sqlite3')
conn.execute('PRAGMA integrity_check')
print(conn.execute('PRAGMA integrity_check').fetchall())
conn.close()"


应该输出 [('ok',)]。

第三步：上传 db_fixed.sqlite3 到 PA 替换：
# 在 PA 的 Consoles 里
# 先停掉 web（在 Web 页面点 Reload 旁边那个按钮）
# 上传 db_fixed.sqlite3 并替换
cp db_fixed.sqlite3 db.sqlite3
chmod 644 db.sqlite3
# 在 Web 页面 Reload

第四步：根本原因解决
以后爬虫跑的时候不要动 db.sqlite3，也不要让 OneDrive 同步它。

本地抓取完毕后，关闭服务，然后把pythonanywhere的web也停掉。备份web的db，然后把本地的db上传。

=======================================爬取小说》===================================










