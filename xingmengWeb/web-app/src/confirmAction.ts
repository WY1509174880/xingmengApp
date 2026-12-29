import { onBeforeUnmount } from 'vue'

// Native dialog supplies focus containment, Escape and keyboard navigation.
export function useConfirmAction(){
  let dismiss:(()=>void)|null=null
  onBeforeUnmount(()=>dismiss?.())
  return (title:string,message:string,label:string)=>new Promise<boolean>(resolve=>{
    if(dismiss){resolve(false);return}
    const dialog=document.createElement('dialog')
    dialog.className='xm-confirm'
    dialog.setAttribute('aria-labelledby','xm-confirm-title')
    const header=document.createElement('h2')
    header.id='xm-confirm-title'
    header.textContent=title
    const body=document.createElement('p')
    body.textContent=message
    const form=document.createElement('form')
    form.method='dialog'
    for(const [value,text,style] of [['cancel','取消','soft'],['accept',label,'gold-btn']]){
      const button=document.createElement('button')
      button.value=value
      button.className=style
      button.textContent=text
      button.autofocus=value==='cancel'
      form.append(button)
    }
    dialog.append(header,body,form)
    document.body.append(dialog)
    // The browser may defer the dialog's close event until the next painted frame.
    const finish=(accepted:boolean)=>{
      dialog.onclose=null
      if(dialog.open)dialog.close(accepted?'accept':'cancel')
      dialog.remove()
      dismiss=null
      resolve(accepted)
    }
    dismiss=()=>finish(false)
    form.onsubmit=event=>{
      event.preventDefault()
      finish(event.submitter instanceof HTMLButtonElement && event.submitter.value==='accept')
    }
    dialog.oncancel=event=>{
      event.preventDefault()
      finish(false)
    }
    dialog.onclose=dismiss
    dialog.showModal()
  })
}
