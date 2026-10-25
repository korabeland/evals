const canvas=document.querySelector('canvas'),ctx=canvas.getContext('2d');
const g=ctx.createLinearGradient(0,0,800,600);g.addColorStop(0,'#101725');g.addColorStop(1,'#432857');ctx.fillStyle=g;ctx.fillRect(0,0,800,600);
ctx.fillStyle='#ffd889';ctx.beginPath();ctx.arc(590,155,72,0,Math.PI*2);ctx.fill();
ctx.fillStyle='#72d4c0';ctx.fillRect(250,245,300,230);ctx.fillStyle='#17384b';ctx.beginPath();ctx.moveTo(230,255);ctx.lineTo(400,130);ctx.lineTo(570,255);ctx.fill();
