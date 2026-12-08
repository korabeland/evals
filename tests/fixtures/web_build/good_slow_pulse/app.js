const canvas=document.querySelector('canvas'),ctx=canvas.getContext('2d');
const start=Date.now()-1068;
function draw(){
  const pulse=Math.sin(2*Math.PI*(Date.now()-start)/3000);
  ctx.fillStyle='#101725';ctx.fillRect(0,0,800,600);
  ctx.fillStyle=`rgb(${Math.round(60+16*pulse)},${Math.round(80+16*pulse)},${Math.round(110+16*pulse)})`;
  ctx.beginPath();ctx.arc(400,300,180,0,Math.PI*2);ctx.fill();
  requestAnimationFrame(draw);
}
draw();
