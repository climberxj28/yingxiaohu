import { request } from './api'
export type Advice = {id:number;patient_id:number;patient_name?:string;report_id:number;report_date:string;organ:string;status:'pending'|'confirmed';project:string;frequency:string;explanation:string;color_level:'red'|'yellow'|'blue'|'green'|'unclassified';attribution:string;draft?:{references:{rule_id:string;title:string;reason:string}[];rule_version:string;llm_executed:boolean};reviews?:{note:string;before:Record<string,unknown>;after:Record<string,unknown>;created_at:string}[]}
export type TrackingRecord={finding_id:number;report_id:number;exam_date:string;organ:string;location:string;finding_type:string;size_mm:number;source_text:string;modality:string;track_id:number|null;status:string;method:string|null;basis:string}
export const adviceApi={
 list:(id:number)=>request<Advice[]>(`/patients/${id}/followup-advice`),
 refresh:(id:number)=>request<Advice[]>(`/patients/${id}/followup-advice/refresh`,{method:'POST'},90000),
 confirm:(id:number,body:{project:string;frequency:string;explanation:string;color_level:string;note:string;report_and_associations_checked:true})=>request<Advice>(`/followup-advice/${id}/confirm`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}),
 queue:()=>request<Advice[]>('/followup-advice/work-queue'),
 tracking:(id:number)=>request<TrackingRecord[]>(`/patients/${id}/lesion-tracking`),
 correct:(id:number,track_id:number|null,note:string)=>request<{notice:string}>(`/findings/${id}/tracking-correction`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({track_id,note})})
}
