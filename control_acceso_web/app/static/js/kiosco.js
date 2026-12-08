// Kiosco de alumnos: identificación solo con el rostro, número de control tecleado (o lector
// de código de barras USB), cámara y verificación facial (compara el rostro con la foto)
(function () {
  var csrf = document.querySelector('meta[name="csrf-token"]').content;
  var form = document.getElementById('form-kiosco');
  var campo = document.getElementById('numero');
  var caja = document.getElementById('resultado');
  var vistaEspera = document.getElementById('vista-espera');
  var vistaFicha = document.getElementById('vista-ficha');
  var barra = document.getElementById('progreso');
  var ocupado = false;
  var temporizador = null;
  var lector = null;

  // ---------------------------------------------------------------- reloj
  function reloj() {
    var d = new Date();
    document.getElementById('reloj').textContent = d.toLocaleTimeString('es-MX', { hour: '2-digit', minute: '2-digit' });
    document.getElementById('fecha').textContent = d.toLocaleDateString('es-MX', { weekday: 'long', day: 'numeric', month: 'long' });
  }
  reloj();
  setInterval(reloj, 15000);

  // El campo siempre conserva el foco: el alumno solo teclea y presiona Enter
  function enfocar() { if (document.activeElement !== campo) campo.focus(); }
  document.addEventListener('click', function (e) {
    if (!e.target.closest('button, a, input')) enfocar();
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') { campo.value = ''; volverAEspera(); }
    else if (e.target !== campo && e.key.length === 1 && !e.ctrlKey && !e.metaKey) enfocar();
  });

  // ---------------------------------------------------------------- sonido
  var audio = null;
  function pitido(ok) {
    try {
      audio = audio || new (window.AudioContext || window.webkitAudioContext)();
      (ok ? [880, 1320] : [300, 220]).forEach(function (f, i) {
        var o = audio.createOscillator(), g = audio.createGain();
        o.frequency.value = f; o.type = ok ? 'sine' : 'square';
        g.gain.value = 0.08;
        o.connect(g); g.connect(audio.destination);
        o.start(audio.currentTime + i * 0.16); o.stop(audio.currentTime + i * 0.16 + 0.14);
      });
    } catch (e) { /* sin sonido */ }
  }

  // ---------------------------------------------------------------- pantalla
  function poner(id, texto) { document.getElementById(id).textContent = texto == null || texto === '' ? '—' : texto; }

  function volverAEspera() {
    clearTimeout(temporizador);
    registroEnPantalla = null;
    ponerRostro(null);
    caja.className = 'k-resultado espera';
    vistaFicha.classList.add('oculto');
    vistaEspera.classList.remove('oculto');
    barra.style.transition = 'none';
    barra.style.width = '0';
    enfocar();
  }

  function mostrar(r) {
    registroEnPantalla = null;
    var estado = r.error ? 'denegado' : r.resultado;
    caja.className = 'k-resultado ' + estado;
    vistaEspera.classList.add('oculto');
    vistaFicha.classList.remove('oculto');

    // Número de control que no existe: la base responde "denegado" sin persona
    var noRegistrado = !r.error && !r.titulo && r.resultado === 'denegado' && !r.id_persona;
    var titulo = r.titulo || (r.error ? 'NO SE PUDO REGISTRAR'
      : r.resultado === 'permitido' ? 'ENTRADA REGISTRADA'
      : r.resultado === 'repetido' ? 'YA ESTABAS REGISTRADO'
      : noRegistrado ? 'NO REGISTRADO'
      : 'ACCESO DENEGADO');
    poner('estado', titulo);
    poner('nombre', r.persona || (r.error ? '' : noRegistrado ? 'No encontramos ese número de control' : 'Alumno no identificado'));
    poner('control', r.numero_control);
    poner('carrera', r.carrera);
    poner('semestre', r.semestre ? r.semestre + '.º' : '');
    poner('hora', r.hora);
    var mensaje = r.error || r.mensaje;
    if (r.resultado === 'permitido') mensaje = 'Muestra tu credencial al personal de vigilancia.';
    if (r.resultado === 'repetido') mensaje = 'Tu entrada ya quedó registrada a las ' + r.hora + '.';
    if (noRegistrado) mensaje = 'El número ' + (r.dato || '') + ' no está registrado en el sistema. '
                              + 'Revisa que esté bien escrito o acude con el personal de vigilancia.';
    poner('mensaje', mensaje);

    var img = document.getElementById('foto');
    var sinFoto = document.getElementById('sin-foto');
    if (r.foto) {
      img.src = r.foto;
      img.classList.remove('oculto');
      sinFoto.classList.add('oculto');
      document.getElementById('foto-ejemplo').classList.toggle('oculto', !r.foto_ejemplo);
    } else {
      img.removeAttribute('src');
      img.classList.add('oculto');
      sinFoto.classList.remove('oculto');
      document.getElementById('foto-ejemplo').classList.add('oculto');
    }

    pitido(r.resultado === 'permitido');
    ponerRostro(null);
    cuentaRegresiva((KIOSCO.segundos || 6) + (estado === 'permitido' ? 0 : 2));
  }

  // Cuenta regresiva y vuelta a la pantalla de espera
  function cuentaRegresiva(segundos) {
    clearTimeout(temporizador);
    barra.style.transition = 'none';
    barra.style.width = '100%';
    void barra.offsetWidth;
    barra.style.transition = 'width ' + segundos + 's linear';
    barra.style.width = '0';
    temporizador = setTimeout(volverAEspera, segundos * 1000);
  }

  function enviar(dato) {
    dato = (dato || '').trim();
    if (!dato || ocupado) return Promise.resolve();
    ocupado = true;
    var rostro = capturarRostro();          // el rostro de quien está frente al kiosco en este momento
    return fetch(KIOSCO.registrar, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf, 'Accept': 'application/json' },
      body: JSON.stringify({ dato: dato, punto: KIOSCO.punto })
    }).then(function (resp) {
      if (resp.status === 401) { window.location.reload(); return null; }
      return resp.json();
    }).then(function (r) {
      if (!r) return;
      r.dato = dato;                        // para decir qué número no está registrado
      mostrar(r);
      if (r.resultado === 'permitido' && r.id_registro && r.id_persona) verificarRostro(r, rostro);
    })
      .catch(function () { mostrar({ error: 'Sin conexión con el servidor. Avisa al personal de vigilancia.' }); })
      .finally(function () { setTimeout(function () { ocupado = false; }, 1200); });
  }

  // El número de control solo admite dígitos: se eliminan letras y símbolos al teclear o pegar
  campo.addEventListener('input', function () {
    var limpio = campo.value.replace(/\D/g, '').slice(0, 10);
    if (limpio !== campo.value) campo.value = limpio;
  });

  form.addEventListener('submit', function (e) {
    e.preventDefault();
    var dato = campo.value;
    campo.value = '';
    enviar(dato);
    enfocar();
  });

  // ---------------------------------------------------------------- reconocimiento facial
  // Se usa la librería face-api (incluida en el proyecto): detecta el rostro y calcula un
  // descriptor de 128 números. La distancia entre el descriptor de la cámara y el de la
  // foto registrada se envía al servidor y PostgreSQL decide si coincide (fn_registrar_verificacion).
  var estadoFacial = document.getElementById('estado-facial');
  var cajaRostro = document.getElementById('rostro');
  var modelosListos = false;
  var registroEnPantalla = null;            // la verificación solo se muestra si sigue en pantalla esa entrada
  var descriptoresFoto = {};                // caché: id_persona → descriptor de su foto

  function avisoFacial(texto, clase) {
    estadoFacial.textContent = 'Reconocimiento facial: ' + texto;
    estadoFacial.className = 'k-ayuda k-facial ' + (clase || '');
  }

  function cargarModelos() {
    if (!window.faceapi) { avisoFacial('no se pudo cargar la librería.', 'error'); return; }
    Promise.all([
      faceapi.nets.ssdMobilenetv1.loadFromUri(KIOSCO.modelos),
      faceapi.nets.faceLandmark68Net.loadFromUri(KIOSCO.modelos),
      faceapi.nets.faceRecognitionNet.loadFromUri(KIOSCO.modelos)
    ]).then(function () {
      // Calentamiento: la primera detección es la más lenta; se hace ahora con un cuadro vacío
      var c = document.createElement('canvas'); c.width = 160; c.height = 120;
      return faceapi.detectSingleFace(c, new faceapi.SsdMobilenetv1Options()).then(function () {}, function () {});
    }).then(function () {
      modelosListos = true;
      avisoFacial('cargando rostros registrados…');
      return cargarRostros();
    }).catch(function () { avisoFacial('no se pudieron cargar los modelos.', 'error'); });
  }
  window.addEventListener('load', cargarModelos);

  function videoCamara() { return document.querySelector('#lector video'); }
  function camaraEncendida() { var v = videoCamara(); return !!(v && v.readyState >= 2 && !v.paused); }

  // Copia el cuadro actual de la cámara (así no importa si el alumno se mueve después)
  function capturarRostro() {
    var v = videoCamara();
    if (!modelosListos || !camaraEncendida()) return null;
    var c = document.createElement('canvas');
    c.width = v.videoWidth; c.height = v.videoHeight;
    c.getContext('2d').drawImage(v, 0, 0, c.width, c.height);
    return c;
  }

  function descriptor(entrada) {
    var opciones = new faceapi.SsdMobilenetv1Options({ minConfidence: 0.4 });   // detector más preciso que el "tiny"
    return faceapi.detectSingleFace(entrada, opciones).withFaceLandmarks().withFaceDescriptor()
      .then(function (d) { return d ? d.descriptor : null; });
  }

  function descriptorFoto(r) {
    if (descriptoresFoto[r.id_persona]) return Promise.resolve(descriptoresFoto[r.id_persona]);
    return new Promise(function (ok, mal) {
      var img = new Image();
      img.onload = function () { ok(img); };
      img.onerror = mal;
      img.src = r.foto;
    }).then(descriptor).then(function (d) { if (d) descriptoresFoto[r.id_persona] = d; return d; });
  }

  function ponerRostro(resultado, texto) {
    if (!resultado) { cajaRostro.className = 'k-rostro oculto'; cajaRostro.textContent = ''; return; }
    cajaRostro.className = 'k-rostro ' + resultado;
    cajaRostro.textContent = texto;
  }

  function verificarRostro(r, rostro) {
    registroEnPantalla = r.id_registro;
    if (!modelosListos || !rostro) {
      ponerRostro('no_disponible', modelosListos ? 'Rostro sin verificar: cámara apagada' : 'Rostro sin verificar');
      return;
    }
    ponerRostro('verificando', 'Verificando rostro…');
    cuentaRegresiva((KIOSCO.segundos || 6) + 6);          // más tiempo mientras se compara el rostro
    var calculo = r.foto_ejemplo
      ? Promise.resolve(null)                                   // sin foto real: el servidor registra "sin_foto"
      : Promise.all([descriptor(rostro), descriptorFoto(r)]).then(function (d) {
          return d[0] && d[1] ? faceapi.euclideanDistance(d[0], d[1]) : null;
        });
    calculo.then(function (distancia) {
      return fetch(KIOSCO.verificacion, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf, 'Accept': 'application/json' },
        body: JSON.stringify({ id_registro: r.id_registro, distancia: distancia })
      }).then(function (resp) { return resp.json(); });
    }).then(function (v) {
      if (registroEnPantalla !== r.id_registro) return;   // la pantalla ya cambió
      if (v.error) { ponerRostro('no_disponible', 'Rostro sin verificar'); return; }
      var pct = v.similitud != null ? ' · ' + Math.round(v.similitud) + ' %' : '';
      var textos = {
        coincide: '✔ Rostro verificado' + pct,
        no_coincide: '⚠ El rostro NO coincide' + pct + ' — guardia: verifique la identidad',
        sin_rostro: 'No se detectó tu rostro: mira a la cámara',
        sin_foto: 'Sin fotografía registrada: rostro sin verificar'
      };
      ponerRostro(v.resultado, textos[v.resultado]);
      if (v.resultado === 'no_coincide') { caja.classList.add('alerta'); pitido(false); cuentaRegresiva(12); }
      else cuentaRegresiva(KIOSCO.segundos || 6);
    }).catch(function () {
      if (registroEnPantalla === r.id_registro) ponerRostro('no_disponible', 'Rostro sin verificar');
    });
  }

  // ---------------------------------------------------------------- identificación solo con el rostro
  // El kiosco conoce los descriptores de las fotos de los alumnos. Mientras está en la
  // pantalla de bienvenida revisa la cámara: si el rostro se parece a uno conocido
  // (distancia ≤ umbral) en dos revisiones seguidas, registra la entrada sin teclear nada.
  var conocidos = [];                       // [{ numero_control, nombre, d: descriptor }]
  var umbral = 0.5;
  var candidato = null, repeticiones = 0, desconocidos = 0, buscando = false;
  var recientes = {};                       // número de control → momento de su último registro por rostro
  var ultimoNoReconocido = 0;               // para no repetir la ficha roja mientras la misma persona sigue ahí

  function cargarImagen(src) {
    return new Promise(function (ok, mal) {
      var img = new Image(); img.onload = function () { ok(img); }; img.onerror = mal; img.src = src;
    });
  }

  function guardarDescriptor(f, d) {
    fetch(KIOSCO.descriptor, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
      body: JSON.stringify({ id_persona: f.id_persona, descriptor: Array.from(d), foto_actualizada: f.foto_actualizada })
    }).catch(function () {});
  }

  function cargarRostros() {
    return fetch(KIOSCO.rostros, { headers: { 'Accept': 'application/json' } })
      .then(function (r) { return r.json(); })
      .then(function (datos) {
        umbral = datos.umbral || 0.5;
        // Una por una: las fotos sin descriptor se procesan y el resultado se guarda en la base
        return datos.rostros.reduce(function (cadena, f) {
          return cadena.then(function () {
            if (f.descriptor) { conocidos.push({ numero_control: f.numero_control, nombre: f.nombre, d: new Float32Array(f.descriptor) }); return; }
            return cargarImagen(f.foto).then(descriptor).then(function (d) {
              if (!d) return;
              conocidos.push({ numero_control: f.numero_control, nombre: f.nombre, d: d });
              guardarDescriptor(f, d);
            }).catch(function () {});
          });
        }, Promise.resolve());
      })
      .then(function () { avisoListo(); })
      .catch(function () { avisoFacial('no se pudieron cargar los rostros registrados.', 'error'); });
  }

  function avisoListo() {
    var n = conocidos.length + (conocidos.length === 1 ? ' rostro registrado' : ' rostros registrados');
    avisoFacial(camaraEncendida() ? 'listo · ' + n + '.' : 'listo · ' + n + ' (encienda la cámara).', 'listo');
  }

  function buscarRostro() {
    if (buscando || ocupado || !modelosListos || !conocidos.length || !camaraEncendida()
        || !vistaFicha.classList.contains('oculto')) return;
    buscando = true;
    descriptor(videoCamara()).then(function (d) {
      if (!d) {                                        // nadie frente a la cámara
        candidato = null; repeticiones = 0;
        if (desconocidos) { desconocidos = 0; avisoListo(); }
        return;
      }
      var mejor = null, distancia = 9;
      conocidos.forEach(function (c) {
        var x = faceapi.euclideanDistance(d, c.d);
        if (x < distancia) { distancia = x; mejor = c; }
      });
      if (mejor && distancia <= umbral) {
        if (desconocidos) { desconocidos = 0; avisoListo(); }
        if (candidato === mejor.numero_control) repeticiones++; else { candidato = mejor.numero_control; repeticiones = 1; }
        var hace = Date.now() - (recientes[candidato] || 0);
        if (repeticiones >= 2 && hace > 60000) {
          recientes[candidato] = Date.now();
          candidato = null; repeticiones = 0;
          enviarRostro(mejor.numero_control, distancia);
        }
      } else {
        candidato = null; repeticiones = 0;
        // Tres revisiones seguidas (unos 2 segundos) sin parecerse a nadie: ficha roja en pantalla.
        // No se guarda en la bitácora porque no hay a quién registrar.
        if (++desconocidos === 3) {
          avisoFacial('rostro no reconocido: escribe tu número de control.', 'error');
          if (Date.now() - ultimoNoReconocido > 15000) {
            ultimoNoReconocido = Date.now();
            mostrar({ resultado: 'denegado', titulo: 'ROSTRO NO RECONOCIDO', persona: 'No te encontramos en el sistema',
                      mensaje: 'Tu rostro no está registrado o no se pudo reconocer. Escribe tu número de control '
                             + 'o acude con el personal de vigilancia.' });
          }
        }
      }
    }).catch(function () {}).then(function () { buscando = false; });
  }
  setInterval(function () {
    // Si el aviso se escribió antes de que el video arrancara, se corrige cuando ya hay imagen
    var aviso = document.getElementById('estado-facial');
    if (modelosListos && aviso && /encienda la cámara/.test(aviso.textContent) && camaraEncendida()) avisoListo();
    buscarRostro();
  }, 700);

  function enviarRostro(control, distancia) {
    if (ocupado) return;
    ocupado = true;
    fetch(KIOSCO.rostro, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf, 'Accept': 'application/json' },
      body: JSON.stringify({ numero_control: control, distancia: distancia, punto: KIOSCO.punto })
    }).then(function (resp) {
      if (resp.status === 401) { window.location.reload(); return null; }
      return resp.json();
    }).then(function (r) {
      if (!r) return;
      mostrar(r);
      if (!r.error && r.similitud != null) {
        ponerRostro('coincide', '☺ Identificado por tu rostro · ' + Math.round(r.similitud) + ' %');
      }
    }).catch(function () { mostrar({ error: 'Sin conexión con el servidor. Avisa al personal de vigilancia.' }); })
      .then(function () { setTimeout(function () { ocupado = false; }, 1200); });
  }

  // ---------------------------------------------------------------- cámara
  var btnCamara = document.getElementById('btn-camara');
  var estadoCamara = document.getElementById('estado-camara');

  function guardarPreferencia(valor) { try { localStorage.setItem('kiosco_camara', valor); } catch (e) { /* sin almacenamiento */ } }
  function preferencia() { try { return localStorage.getItem('kiosco_camara') === '1'; } catch (e) { return false; } }

  function formatos() {
    var F = window.Html5QrcodeSupportedFormats;
    return F ? [F.QR_CODE, F.CODE_128, F.CODE_39, F.CODE_93, F.ITF, F.EAN_13, F.CODABAR] : undefined;
  }

  function detenerCamara() {
    if (lector && lector.isScanning) {
      lector.stop().catch(function () {});
    }
    btnCamara.textContent = 'Encender cámara';
    estadoCamara.textContent = '';
    guardarPreferencia('0');
    if (modelosListos) avisoListo();
  }

  function iniciarCamara() {
    if (!window.isSecureContext) {
      estadoCamara.textContent = 'La cámara solo funciona con https:// (o en localhost).';
      return;
    }
    if (!window.Html5Qrcode) { estadoCamara.textContent = 'No se cargó el lector de códigos.'; return; }
    document.getElementById('lector').innerHTML = '';
    lector = lector || new Html5Qrcode('lector', { formatsToSupport: formatos(), verbose: false });
    estadoCamara.textContent = 'Solicitando permiso para la cámara…';
    lector.start({ facingMode: 'user' }, {
      fps: 10,
      qrbox: function (w, h) { return { width: Math.floor(w * 0.8), height: Math.floor(h * 0.6) }; }
    }, function (texto) {
      if (ocupado) return;
      var envio = enviar(texto);              // primero: así se captura el rostro antes de pausar el video
      lector.pause(true);
      envio.then(function () {
        setTimeout(function () { try { lector.resume(); } catch (e) {} }, 3000);
      });
    }, function () { /* sin código en este cuadro */ }
    ).then(function () {
      btnCamara.textContent = 'Apagar cámara';
      estadoCamara.textContent = 'Cámara encendida: mira a la cámara o acerca el código de tu credencial.';
      guardarPreferencia('1');
      if (modelosListos) avisoListo();
      enfocar();
    }).catch(function (e) {
      estadoCamara.textContent = 'No se pudo abrir la cámara: ' + e;
    });
  }

  // ---------------------------------------------------------------- sesión siempre activa
  // La sesión caduca tras 10 horas sin uso (por ejemplo, un fin de semana). Mientras la
  // pantalla esté abierta se renueva cada 20 minutos; si aun así caducó, se recarga.
  setInterval(function () {
    fetch(KIOSCO.latido, { headers: { 'Accept': 'application/json' } })
      .then(function (r) { if (r.status === 401) window.location.reload(); })
      .catch(function () { /* sin conexión: se intenta en el siguiente latido */ });
  }, 20 * 60 * 1000);

  btnCamara.addEventListener('click', function () {
    if (lector && lector.isScanning) detenerCamara(); else iniciarCamara();
  });
  if (preferencia()) iniciarCamara();
  enfocar();
})();
