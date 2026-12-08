const canvas=document.querySelector('canvas'),ctx=canvas.getContext('2d');
ctx.fillStyle='#101725';ctx.fillRect(0,0,800,600);
ctx.fillStyle='rgb(51,71,101)';
ctx.beginPath();ctx.arc(400,300,180,0,Math.PI*2);ctx.fill();
