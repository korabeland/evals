const canvas=document.querySelector('canvas'),ctx=canvas.getContext('2d');let x=100,speed=1,responded=false;
canvas.addEventListener('pointermove',event=>{if(event.buttons&&!responded){speed=6;responded=true}});
function frame(){x+=speed;ctx.fillStyle='#10263b';ctx.fillRect(0,0,800,600);ctx.fillStyle='#e8b456';ctx.fillRect(x,180,180,150);requestAnimationFrame(frame)}
requestAnimationFrame(frame);
