import {DiceRoll} from '@dice-roller/rpg-dice-roller'
export const info={id:'dice',name:'Dice Roller',description:'Bounded dice notation for tabletop cards'}
export function init(router){
  router.get('/status',(_,res)=>res.json({ready:true,engine:'@dice-roller/rpg-dice-roller'}))
  router.post('/roll',(req,res)=>{
    const notation=String(req.body?.notation??req.body?.expression??'').replace(/\s/g,'').toLowerCase()
    if(!/^(?:[1-9]\d?)?d[1-9]\d{0,3}(?:(?:kh|kl|dh|dl)[1-9]\d?)?(?:[+-]\d{1,5})?$/.test(notation))
      return res.status(422).json({error:'请输入 1d20+3 或 4d6kh3 等骰式'})
    const roll=new DiceRoll(notation)
    res.json({total:roll.total,notation,output:roll.output})
  })
}
