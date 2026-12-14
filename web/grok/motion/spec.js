// Geometry is authored once, in the 100-unit Open Bot Avatar coordinate system.
window.ZivoraSpec = {
  family:[
    {version:1,id:'ray',name:'蝠鲼',body:{path:'M8 36 C8 25 19 33 29 26 C41 16 59 16 71 26 C81 33 92 25 92 36 C92 53 70 75 50 75 C30 75 8 53 8 36 Z'},eyes:{x:50,y:45,spacing:21,scale:1.24}},
    {version:1,id:'star',name:'海星',body:{path:'M50 9 C62 9 61 28 69 30 C77 32 91 28 91 40 C91 50 77 54 76 61 C75 68 84 83 74 87 C65 91 58 79 50 79 C42 79 35 91 26 87 C16 83 25 68 24 61 C23 54 9 50 9 40 C9 28 23 32 31 30 C39 28 38 9 50 9 Z'},eyes:{x:50,y:50,spacing:20,scale:1.17}},
    {version:1,id:'shell',name:'扇贝',body:{path:'M12 58 C5 48 8 38 17 35 C15 24 24 16 35 20 C42 10 58 10 65 20 C76 16 85 24 83 35 C92 38 95 48 88 58 C79 71 63 84 50 84 C37 84 21 71 12 58 Z'},eyes:{x:50,y:50,spacing:20,scale:1.17}},
    {version:1,id:'tako',name:'小章鱼',body:{path:'M16 47 C16 25 30 11 50 11 C70 11 84 25 84 47 C84 65 70 74 50 74 C30 74 16 65 16 47 Z'},eyes:{x:50,y:41,spacing:21,scale:1.18}},
    {version:1,id:'jelly',name:'水母',body:{path:'M9 52 C9 30 25 12 50 12 C75 12 91 30 91 52 C91 66 76 71 66 64 C58 72 42 72 34 64 C24 71 9 66 9 52 Z'},eyes:{x:50,y:41,spacing:21,scale:1.18}}
  ],
  mini: {
    version:1,id:'mini',name:'小虎鲸',
    body:{path:'M12 58 C27 55 26 38 38 29 C39 24 36 21 34 18 C30 11 47 11 55 22 C76 19 92 34 92 53 C92 71 77 83 56 83 C36 83 28 73 12 65 Q7 62 12 58 Z'},
    eyes:{x:61,y:48,spacing:19,scale:1.12}
  },
  palette:{mini:'#28437a',ray:'#50c6f2',star:'#ffb52f',shell:'#ff96bd',tako:'#ff8268',jelly:'#b29bff',eyes:'#172039',belly:'#fffaf0'},
  depth:7,
  labels:{sleep:'休息',idle:'待命',listening:'聆听',thinking:'思考',working:'工作',waiting:'等待',blocked:'受阻',done:'完成'},
  // Seconds since entry keep the recoil and the double hop in phase with the event.
  clips:{
    sleep(p) {p.eyes={arc:0,slit:1};p.sy=.9;p.roll=8},
    idle(p,{wave},species) {
      const drift = wave(species === 'jelly' ? 2.8 : 4.2);
      p.lift -= drift * (species === 'jelly' ? 3 : 1.35);
      p.roll += 2*wave(5);
    },
    listening(p,{wave}) {p.roll=9+2*wave(2);p.lift=-3;p.sy=1.05;p.gazeY=-.35},
    thinking(p,{wave}) {
      p.roll -= 8 + 3*wave(4);
      p.pitch += .12;
      p.gazeX = .8*Math.tanh(3*wave(4.6));
      p.squintL = .48;
      p.sy += .04;
    },
    working(p,{wave}) {
      const beat = wave(.62);
      p.sweep = 0;
      p.roll += 5 + 4*beat;
      p.lift += 2*beat;
      p.sy -= .06 + .045*beat;
      p.sx += .035 + .025*beat;
      p.gazeX = .75*Math.tanh(3*wave(1.24));
      p.gazeY = .54;
      p.squintL = p.squintR = .44;
    },
    waiting(p,{wave}) {
      const listen = Math.max(0,wave(3.4))**4;
      p.eyes = {arc:0,slit:0};
      p.roll += 4 + 6*listen;
      p.lift -= 3*listen;
      p.yaw += .25;
      p.gazeY = -.35;
    },
    blocked(p,{wave},species,age) {
      p.roll = -8 + 12*Math.exp(-4*age)*Math.sin(28*age);
      p.sy = .76 + .02*wave(3);
      p.sx = 1.09;
      p.eyes = {arc:0,slit:1};
      p.gazeY = .7;
    },
    done(p,ctx,species,age) {
      const hop = Math.max(0,Math.sin(8*age))*Math.exp(-1.65*age);
      p.eyes = {arc:1,slit:0};
      p.lift -= 10*hop;
      p.roll -= 14*hop;
      p.sy += .09*hop;
      p.sx -= .06*hop;
    }
  }
};
