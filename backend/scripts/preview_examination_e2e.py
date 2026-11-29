"""启动一次性合成浏览器测试后端；关闭外部模型，不读取日常数据库。"""
import argparse
import os
import sys
import uuid
from pathlib import Path

root=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root/'backend'))
args=argparse.ArgumentParser()
args.add_argument('--port',type=int,default=8002)
port=args.parse_args().port
work=root/'work';work.mkdir(exist_ok=True)
os.environ['YXH_DATABASE_URL']='sqlite:///'+(work/('examination-e2e-'+uuid.uuid4().hex[:8]+'.db')).as_posix()
os.environ['YXH_LLM_PROVIDER']='disabled'
os.environ['YXH_VLM_MODEL']=''
os.environ['YXH_SEED_DEMO']='1'
import pymupdf as fitz
photos=work/'examination-photos';photos.mkdir(exist_ok=True)
samples={
 'lung-page1':['合成演示数据 - 胸部CT报告','检查日期：2026-01-01','右肺上叶尖段见一结节，直径约7mm。'],
 'lung-page2':['合成演示数据 - 胸部CT报告续页','诊断意见：肺部结节记录。','仅用于软件测试，不含临床建议。'],
 'thyroid':['合成演示数据 - 甲状腺超声报告','检查日期：2026-01-01','甲状腺右叶见结节，直径约8mm。','C-TIRADS 3类。'],
}
for name,lines in samples.items():
 doc=fitz.open();page=doc.new_page(width=550,height=220)
 for i,line in enumerate(lines):page.insert_text((30,45+i*35),line,fontname='china-s',fontsize=16)
 page.get_pixmap(matrix=fitz.Matrix(1.5,1.5)).save(photos/(name+'.png'));doc.close()
from app.main import app
import uvicorn
print(f'独立合成测试后端 http://127.0.0.1:{port}；模型关闭，Ctrl+C停止。')
uvicorn.run(app,host='127.0.0.1',port=port)
