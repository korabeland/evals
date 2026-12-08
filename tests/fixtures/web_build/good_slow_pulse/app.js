const canvas=document.querySelector('canvas'),ctx=canvas.getContext('2d');
const start=Date.now();
function draw(){
  const pulse=0.5-0.5*Math.cos(2*Math.PI*(Date.now()-start)/3000);
  ctx.fillStyle='#101725';ctx.fillRect(0,0,800,600);
  ctx.fillStyle=`rgb(${Math.round(40+36*pulse)},${Math.round(60+36*pulse)},${Math.round(90+36*pulse)})`;
  ctx.beginPath();ctx.arc(400,300,180,0,Math.PI*2);ctx.fill();
  requestAnimationFrame(draw);
}
draw();
