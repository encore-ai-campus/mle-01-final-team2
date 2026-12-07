import fs from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {Workbook,SpreadsheetFile} from '@oai/artifact-tool';
const dir=path.dirname(fileURLToPath(import.meta.url));
const payload=JSON.parse(await fs.readFile(path.join(dir,'payload.json'),'utf8'));
const wb=Workbook.create();
function col(i){let s='';for(i++;i;i=Math.floor((i-1)/26))s=String.fromCharCode(65+(i-1)%26)+s;return s;}
const notes={
 '공고 검수':'20건. 고정 제공자료 범위 검토이며 전체 공고 완전성은 미확정. N02/N08 HOLD.',
 '조건 검수':'192개 원문 항목. 신규 누락72·부분30은 AI 후보. 승인/수정/보류 입력은 공식 승인과 별개.',
 '원문 검수':'고정 원문128구역. 긴 셀은 원문 이어보기에서 구간별 확인. 좌표는 청크 내 code point, 끝 제외.',
 '기존 조건 대조':'원본103조건의 v2후보144개. 기존 사람 의견은 그대로 보존. 공식 검수 상태 UNREVIEWED.',
 '미해결 이슈':'근거 부족23·부분30, 기존10보류, 공고HOLD2 및 중복3그룹. 미확정 내용 임의 확정 금지.',
 '원문 이어보기':'128개 원문을 빠짐없이 연속 분할한 읽기용 보기. 시작·종료 좌표로 원문 재구성 가능.'
};
for(const [index,data] of payload.sheets.entries()){
 const sh=wb.worksheets.add(data.name),last=col(data.headers.length),end=data.rows.length+7;
 sh.showGridLines=false;
 const all=sh.getRange(`B2:${last}${end}`);all.format.font={name:'Helvetica Neue',size:10,color:'#233B50'};all.format.verticalAlignment='center';all.format.wrapText=true;
 sh.getRange(`B2:${last}2`).format.borders={bottom:{style:'thin',color:'#BBCAD5'}};
 sh.getRange('B2').values=[['공고 원문 누락 조건 '+data.name]];sh.getRange('B2').format.font={name:'Helvetica Neue',size:14,bold:true};sh.getRange('B2').format.wrapText=false;
 sh.getRange('B3').values=[[data.name]];sh.getRange('B5').values=[[notes[data.name]]];sh.getRange('B5').format.wrapText=false;
 sh.getRange('A7').values=[['x']];sh.getRange('A7').format.font={name:'Helvetica Neue',size:10,color:'#BBCAD5'};
 sh.getRange(`B7:${last}7`).values=[data.headers];
 sh.getRange(`B8:${last}${end}`).values=data.rows.map(row=>row.map(v=>typeof v==='string'&&v.startsWith('=')?"'"+v:v));
 for(let j=0;j<data.headers.length;j++)sh.getRange(`${col(j+1)}7:${col(j+1)}${end}`).format.columnWidth=data.wide.includes(j)?72:26;
 sh.getRange(`B7:B${end}`).format.columnWidth=data.name==='조건 검수'?36:26;
 if(data.name==='원문 검수')sh.getRange(`F7:F${end}`).format.columnWidth=110;
 if(data.name==='원문 이어보기')sh.getRange(`G7:G${end}`).format.columnWidth=110;
 const table=sh.tables.add(`B7:${last}${end}`,true,'SourceReview'+index);table.style='TableStyleLight1';
 sh.getRange(`B8:${last}${end}`).format.fill='#FFFFFF';
 sh.getRange(`B7:${last}7`).format.fill='#F2F2F2';sh.getRange(`B7:${last}7`).format.font.bold=true;sh.getRange(`B7:${last}7`).format.horizontalAlignment='center';
 for(const j of data.editable)sh.getRange(`${col(j+1)}8:${col(j+1)}${end}`).format.fill='#FFF2CC';
 if(data.name==='조건 검수')sh.getRange(`Q8:Q${end}`).dataValidation={rule:{type:'list',values:['승인','수정','보류']}};
 if(data.name==='공고 검수')sh.getRange(`U8:U${end}`).dataValidation={rule:{type:'list',values:['승인','수정','보류']}};
 // Estimate wrap height from the actual displayed values. Excel limits a row to 409 points.
 sh.getRange(`B7:${last}${end}`).format.rowHeight=14;
 sh.getRange(`B7:${last}7`).format.rowHeight=42;
 for(let i=0;i<data.rows.length;i++){
   let lines=1;
   data.rows[i].forEach((v,j)=>{
     const chars=data.wide.includes(j)?40:17;
     const n=String(v??'').split('\n').reduce((n,t)=>n+Math.max(1,Math.ceil([...t].length/chars)),0);
     lines=Math.max(lines,n);
   });
   sh.getRange(`B${i+8}:${last}${i+8}`).format.rowHeight=Math.min(409,Math.max(14,lines*14));
 }
 sh.freezePanes.freezeRows(7);sh.freezePanes.freezeColumns(data.name==='조건 검수'?4:3);
 sh.getRange(`A1:A${end}`).format.columnWidth=2.83203125;
}
wb.recalculate();
console.log((await wb.inspect({kind:'table',range:'공고 검수!B7:H10',include:'values',tableMaxRows:4,tableMaxCols:7,maxChars:1800})).ndjson);
const xlsx=await SpreadsheetFile.exportXlsx(wb);await xlsx.save(path.join(dir,'..','missing_condition_human_review.xlsx'));
for(const data of payload.sheets){
 const area=data.name==='조건 검수'?'B7:H9':data.name==='원문 이어보기'?'B7:G9':data.name==='기존 조건 대조'?'B7:G9':data.name==='원문 검수'?'B7:F9':'B7:G10';
 const blob=await wb.render({sheetName:data.name,range:area,scale:1,format:'png'});
 await fs.writeFile(path.join(dir,`preview_${data.name}.png`),new Uint8Array(await blob.arrayBuffer()));
}
