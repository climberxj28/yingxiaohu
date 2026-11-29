import { request } from './api'
import type { Advice } from './adviceApi'
import type { OcrScanDraft, ReportIntake, UploadedOriginalFile } from './types'
export type ExaminationItem=Advice & {finding_id:number;location:string;finding_type:string;size_mm:number;report_title:string;report_review_status:string;track_id:number|null;association_status:string;source_text:string;source_medical_grade:string|null}
export type Examination={id:number;patient_id:number;exam_date:string;report_ids:number[];card:{id:number;status:'draft'|'pending'|'confirmed';priority:Advice['color_level'];confirmed_priority:Advice['color_level'];items:ExaminationItem[];pending_report_ids:number[]};radar:Record<string,Advice['color_level']>;radar_axes:string[];radar_scale:string[];notice:string}
export type MultiPageDraft=OcrScanDraft & {original_files:UploadedOriginalFile[];page_spans:{page_start:number;page_count:number;filename:string}[]}
export const examinationApi={
 list:(id:number)=>request<Examination[]>(`/patients/${id}/examinations`,{},30000),
 scan:(files:File[])=>{const body=new FormData();files.forEach(f=>body.append('files',f));return request<MultiPageDraft>('/reports/scan-pages',{method:'POST',body},300000)},
 submit:(id:number,body:{request_id:string;exam_date:string;reports:{report:ReportIntake;original_files:UploadedOriginalFile[]}[]})=>request<{examination_id:number;report_ids:number[]}>(`/patients/${id}/examinations`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)},45000),
 pages:(id:number)=>request<{position:number;page_start:number;page_count:number;original_file:UploadedOriginalFile}[]>(`/reports/${id}/pages`),
}
