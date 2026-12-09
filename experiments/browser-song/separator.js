importScripts("assets.js");

onmessage = async ({data}) => {
  try {
    const channels = data.channels || data;
    const model = await modelFile("UVR-MDX-NET-Voc_FT.onnx",
      "534b2070fcc7df514b13ef660dc8cbb328679c2374d04354a5c42bb14ecce111",66762490,"vocal separator",data.modelURL);
    postMessage({status:"Loading vocal separator…"});
    const runtime = data.runtime || new URL("assets/",self.location.href).href;
    importScripts(data.fftURL || "assets/KissFFT.js",runtime+"ort.wasm.min.js");
    ort.env.wasm.wasmPaths = runtime;
    ort.env.wasm.numThreads = crossOriginIsolated ? Math.min(2, navigator.hardwareConcurrency || 1) : 1;
    const session = await ort.InferenceSession.create(await model.arrayBuffer(), {executionProviders:["wasm"]});
    const fft = KissFFTModule({});
    const size = 7680, hop = 1024, frames = 256, bins = 3072;
    const trim = size/2, length = hop*(frames-1), step = length-2*trim;
    const forward = fft._kiss_fftr_alloc(size,0,0,0), inverse = fft._kiss_fftr_alloc(size,1,0,0);
    const input = fft._malloc(size*4), spectrum = fft._malloc((size+2)*4);
    const samples = new Float32Array(fft.HEAPU8.buffer,input,size);
    const complex = new Float32Array(fft.HEAPU8.buffer,spectrum,size+2);
    const window = Float32Array.from({length:size},(_,i)=>(1-Math.cos(2*Math.PI*i/size))/2);
    const norm = new Float32Array(length+size);
    for(let f=0; f<frames; f++)
      for(let i=0; i<size; i++) norm[f*hop+i] += window[i]*window[i];
    const output = new Float32Array(channels[0].length);
    const packed = new Float32Array(4*bins*frames);
    const plane = bins*frames;
    for(let start=0; start<output.length; start+=step) {
      postMessage({status:"Isolating vocals · tile "+(1+start/step)+" of "+Math.ceil(output.length/step)});
      for(let ch=0; ch<2; ch++) {
        for(let f=0; f<frames; f++) {
          const tileOffset = f*hop-trim;
          const sourceOffset = start-trim+tileOffset;
          samples.fill(0);
          const first = Math.max(0,-tileOffset,-sourceOffset);
          const end = Math.min(size,length-tileOffset,output.length-sourceOffset);
          for(let i=first;i<end;i++) samples[i]=channels[ch][sourceOffset+i]*window[i];
          fft._kiss_fftr(forward,input,spectrum);
          for(let b=3;b<bins;b++) {
            const dest = ch*2*plane+b*frames+f;
            packed[dest] = complex[2*b]; packed[dest+plane] = complex[2*b+1];
          }
        }
      }
      const tensor = new ort.Tensor("float32",packed,[1,4,bins,frames]);
      const prediction = (await session.run({[session.inputNames[0]]:tensor}))[session.outputNames[0]];
      const y = prediction.data, sum = new Float32Array(norm.length);
      for(let f=0;f<frames;f++) {
        complex.fill(0);
        for(let b=0;b<bins;b++) {
          const k=b*frames+f;
          complex[2*b]=(y[k]+y[2*plane+k])/2;
          complex[2*b+1]=(y[plane+k]+y[3*plane+k])/2;
        }
        fft._kiss_fftri(inverse,spectrum,input);
        for(let i=0;i<size;i++) sum[f*hop+i]+=samples[i]*window[i]/size;
      }
      tensor.dispose(); prediction.dispose();
      for(let i=0;i<Math.min(step,output.length-start);i++) output[start+i]=1.021*sum[2*trim+i]/norm[2*trim+i];
    }
    await session.release();
    postMessage({result:output},[output.buffer]);
  } catch (e) { postMessage({error:"Vocal separation failed. "+(e.message || e)}); }
};
