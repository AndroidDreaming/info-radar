@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
rem 在脚本所在目录运行；密钥等配置全部来自环境变量（见 README「配置」一节），不要写进这个文件
cd /d "%~dp0"
if not exist output mkdir output
echo [%date% %time%] info-radar start >> output\run.log
python info_radar.py %* >> output\run.log 2>&1
set RC=%errorlevel%
echo [%date% %time%] done, exit=%RC% >> output\run.log
exit /b %RC%
