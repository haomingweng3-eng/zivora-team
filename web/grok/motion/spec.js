// Geometry is authored once, in the 100-unit Open Bot Avatar coordinate system.
window.ZivoraSpec = {
  family:[
    {version:1,id:'tako',name:'小章鱼',body:{path:'M18 56 C13 26 34 13 50 13 S87 26 82 56 Q98 83 73 76 Q63 93 50 78 Q36 93 27 76 Q2 83 18 56 Z'},eyes:{x:50,y:44,spacing:16,scale:1.2}},
    {version:1,id:'jelly',name:'水母',body:{path:'M10 53 C10 29 28 12 50 12 S90 29 90 53 Q90 62 77 62 V76 Q77 90 65 81 L61 64 H57 V84 Q50 95 43 84 V64 H39 L35 81 Q23 90 23 76 V62 Q10 62 10 53 Z'},eyes:{x:50,y:40,spacing:17,scale:1.1}}
  ],
  mini: {
    version:1, id:'mini', name:'Mini',
    body:{path:'M9 78 C12 60 24 40 38 34 C38 26 34 23 31 19 C27 14 46 9 65 28 C85 28 95 47 89 66 C86 83 64 91 45 86 C32 83 23 73 12 81 Q8 83 9 78 Z'},
    eyes:{x:72,y:49,spacing:14,scale:1.06}
  },
  // Pigmentation, applied in the same cross-section coordinates as the body.
  belly:'M19 86 Q42 58 64 66 Q82 73 95 61 L100 100 H19 Z',
  palette:{tako:'#ffa68a',jelly:'#baacf9',body:'#414b55', eyes:'#fffdf7', belly:'#fff2de'},
  depth:10,
  labels:{idle:'待命',thinking:'思考',working:'工作',waiting:'等待',blocked:'受阻',done:'完成'},
  // Seconds since entry keep the recoil and the double hop in phase with the event.
  clips:{
    idle(p,{wave},species) {
      const drift = wave(species === 'jelly' ? 2.8 : 4.2);
      p.lift -= drift * (species === 'jelly' ? 3 : 1.35);
      p.roll += 2*wave(5);
    },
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
