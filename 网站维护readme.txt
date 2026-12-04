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


网站登录界面：
https://gonglingzhang.pythonanywhere.com/auth/register

后台管理员：
https://gonglingzhang.pythonanywhere.com/admin
359490457@qq.com
gonglingzhang
P@ssw0rd

网站需要一个月点一下 ”Run until 1month from today “，免费续一个月使用。
https://www.pythonanywhere.com/user/gonglingzhang/webapps/#tab_id_gonglingzhang_pythonanywhere_com
邮箱：qq邮箱
账号密码：名字拼音 	复姓@

邮箱验证功能：
https://onboarding.brevo.com/account/register



爬虫自动抓取小说：（脚本目录：mynovelsite\novel_content\management\commands\）
pythonanywhere网站可能无法抓取，可以把sqlite3下载到本地，抓取完毕后再传上去。
绍宋：
首次抓取执行命令：
python manage.py import_shuqidao_shaosong --novel-id 7236 --author "榴弹怕水" 
非首次抓取执行命令，强制覆盖：
python manage.py import_shuqidao_shaosong --novel-id 7236 --author "榴弹怕水" --force


