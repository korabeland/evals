const canvas=document.querySelector('canvas'),ctx=canvas.getContext('2d');let shift=0,responded=false,time=0;
canvas.addEventListener('pointermove',event=>{if(event.buttons&& !responded){shift=event.offsetX<400?-90:90;responded=true}});
function frame(){time+=.04;ctx.fillStyle='#10263b';ctx.fillRect(0,0,800,600);ctx.fillStyle='#e8b456';ctx.fillRect(180+shift,160,440,280);ctx.fillStyle=`rgba(90,190,230,${.35+.25*Math.sin(time)})`;ctx.fillRect(220,190,360,8);requestAnimationFrame(frame)}
requestAnimationFrame(frame);
