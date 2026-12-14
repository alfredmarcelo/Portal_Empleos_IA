import {
  postAplicarAutomatizacion,
  cancelarAplicacionAutomatica,
  actualizarPerfilDatosUsuario,
  abrirAccesoManualComputrabajo,
  abrirAccesoManualAldaba,
  iniciarOAuthCorreoVacantes,
  consultarEstadoOAuthCorreo,
  actualizarCorreoVacantesUsuario,
} from "./chatTransport";
import {
  obtenerClavesVacanteLocal,
  buscarEstadoLocalVacante,
  guardarEstadoLocalVacante,
  esPlataformaConCedula,
  usuarioTieneDocumento,
  obtenerEstadoNoExisteVacante,
  obtenerEstadoEjecucionAuto,
  guardarEstadoEjecucionAuto,
  registrarAbortControllerAuto,
  liberarAbortControllerAuto,
  estaAutomatizacionCancelada,
  interrumpirEjecucionAuto,
  registrarJobPollerLocal,
  liberarJobPollerLocal,
  sincronizarTrabajosActivosUsuario,
  resolverPlataformaVacante,
} from "./vacantesEstadoCache";

const NOMBRE_PORTAL_POR_KEY = {
  empleateya: "Empléate Ya",
  chiripas: "Chiripas",
  computrabajo: "Computrabajo",
  aldaba: "Aldaba",
  tuempleord: "Tu Empleo RD",
  trabajosdiarios: "TrabajosDiarios",
};

/**
 * Resuelve claves y banderas de plataforma a partir de `infoVac`.
 */
export function resolverContextoPortalVacante(infoVac = {}) {
  const portalKey = resolverPlataformaVacante(infoVac);
  return {
    portalKey,
    nombrePortalUi: NOMBRE_PORTAL_POR_KEY[portalKey] || "TrabajosDiarios",
    esEmpleateYa: portalKey === "empleateya",
    esChiripas: portalKey === "chiripas",
    esComputrabajo: portalKey === "computrabajo",
    esAldaba: portalKey === "aldaba",
    esTuEmpleoRD: portalKey === "tuempleord",
  };
}

/**
 * Ejecuta en segundo plano la automatización de una vacante y publica todo su progreso y resultado
 * en el almacén compartido `vacantesEstadoCache`.
 */
export async function ejecutarAutomatizacionVacante({
  infoVac,
  ofertaObj = null,
  usuario = null,
  setUsuario = null,
  refrescarUsuario = null,
  cvSeleccionado = "automatico",
  enviarReal = true,
  disponibleAuto = true,
  onBloqueoLocal = null,
  usuarioOverride = null,
} = {}) {
  if (!infoVac) return null;
  let usrAct = usuarioOverride || usuario;
  const {
    portalKey,
    nombrePortalUi,
    esEmpleateYa,
    esChiripas,
    esComputrabajo,
    esAldaba,
    esTuEmpleoRD,
  } = resolverContextoPortalVacante(infoVac);

  const necesitaVerificarEnBd = (u) => {
    if (!u) return false;
    const perfOk = Boolean(u?.plataformas_cuentas?.[portalKey]?.perfil_plataforma_completo);
    const faltaBasico =
      !esChiripas &&
      !esComputrabajo &&
      !esAldaba &&
      !esTuEmpleoRD &&
      !perfOk &&
      (!u?.genero || !u?.fecha_nacimiento);
    const yaRegistradaEy = Boolean(
      u?.plataformas_registradas?.empleateya ?? u?.plataformas_cuentas?.empleateya?.registrada
    );
    const faltaDoc =
      esEmpleateYa &&
      !yaRegistradaEy &&
      (!usuarioTieneDocumento(u) || !u?.tipo_documento || !u?.nacionalidad);
    return faltaBasico || faltaDoc;
  };

  let uidDisparo = usrAct?.usuario_id || "";
  const claveDisparo = obtenerClavesVacanteLocal(infoVac)[0];
  const publicarEstadoVacante = (parcial) =>
    guardarEstadoEjecucionAuto(uidDisparo, infoVac, {
      origen: "panel",
      ...(ofertaObj ? { ofertaObj } : {}),
      ...parcial,
    });

  if (obtenerEstadoEjecucionAuto(uidDisparo, infoVac)?.estadoAuto === "running") {
    return null;
  }

  const estCacheNoExInicial = ofertaObj ? obtenerEstadoNoExisteVacante(usrAct, ofertaObj) : null;
  const bloqueoInicial = estCacheNoExInicial || buscarEstadoLocalVacante(usrAct, infoVac);
  if (bloqueoInicial?.bloqueada) {
    if (typeof onBloqueoLocal === "function") {
      onBloqueoLocal(bloqueoInicial);
    }
    publicarEstadoVacante({
      estadoAuto: bloqueoInicial.postulada ? "done" : "error",
      jobId: "",
      mensajeAuto: bloqueoInicial.mensaje || "Esta vacante está bloqueada y no permite nuevos intentos.",
      pideDatosPerfil: false,
    });
    return null;
  }

  if (!enviarReal && disponibleAuto !== true) return null;

  // Activar estado visual "running" de forma inmediata antes de cualquier espera de red
  const { idOferta = "", urlOferta = "", urlPostular = "", puesto = "", empresa = "" } = infoVac;
  const msgInicial = usrAct?.correo_vacantes
    ? enviarReal
      ? `Verificando cuenta y enviando postulación real con ${usrAct.correo_vacantes}...`
      : `Verificando cuenta en la plataforma con ${usrAct.correo_vacantes}...`
    : "Verificando sesión y preparando automatización...";

  publicarEstadoVacante({
    estadoAuto: "running",
    mensajeAuto: msgInicial,
    resultadoAuto: null,
    noCumpleRequisitosInfo: null,
    requiereAccesoManual: null,
    pideDatosPerfil: false,
    pendienteEnviarReal: false,
  });

  const abortCtrl = new AbortController();
  registrarAbortControllerAuto(uidDisparo, infoVac, abortCtrl);

  if (!usuarioOverride && necesitaVerificarEnBd(usrAct) && typeof refrescarUsuario === "function") {
    try {
      const usrFresco = await refrescarUsuario({ forzar: true });
      if (usrFresco) {
        usrAct = usrFresco;
        uidDisparo = usrAct?.usuario_id || uidDisparo;
      }
    } catch {
      // Continuar con los datos vigentes en sesión si falla la revalidación
    }
  }

  if (abortCtrl.signal.aborted || estaAutomatizacionCancelada(uidDisparo, infoVac, "")) {
    liberarAbortControllerAuto(uidDisparo, infoVac, abortCtrl);
    interrumpirEjecucionAuto(uidDisparo, infoVac, "");
    return null;
  }

  if (!usrAct?.correo_vacantes) {
    liberarAbortControllerAuto(uidDisparo, infoVac, abortCtrl);
    publicarEstadoVacante({
      estadoAuto: "error",
      jobId: "",
      mensajeAuto: "Debes vincular un correo para vacantes antes de aplicar automáticamente.",
    });
    return null;
  }

  if (necesitaVerificarEnBd(usrAct)) {
    liberarAbortControllerAuto(uidDisparo, infoVac, abortCtrl);
    const msgPend = esEmpleateYa
      ? "Para activar tu cuenta en Empléate Ya, indica tu género, fecha de nacimiento, documento (sin guiones) y nacionalidad."
      : "Para activar tu perfil en TrabajosDiarios, indica tu género y fecha de nacimiento.";
    publicarEstadoVacante({
      estadoAuto: "error",
      jobId: "",
      mensajeAuto: msgPend,
      pideDatosPerfil: true,
      pendienteEnviarReal: Boolean(enviarReal),
    });
    return null;
  }

  const estCacheNoEx = ofertaObj ? obtenerEstadoNoExisteVacante(usrAct, ofertaObj) : null;
  const bloqueoActual = estCacheNoEx || buscarEstadoLocalVacante(usrAct, infoVac);
  if (bloqueoActual?.bloqueada) {
    liberarAbortControllerAuto(uidDisparo, infoVac, abortCtrl);
    if (typeof onBloqueoLocal === "function") {
      onBloqueoLocal(bloqueoActual);
    }
    publicarEstadoVacante({
      estadoAuto: bloqueoActual.postulada ? "done" : "error",
      jobId: "",
      mensajeAuto: bloqueoActual.mensaje || "Esta vacante está bloqueada y no permite nuevos intentos.",
      pideDatosPerfil: false,
    });
    return null;
  }

  let jobIdLocal = "";

  try {
    const res = await postAplicarAutomatizacion(
      {
        id_oferta: idOferta || undefined,
        url_oferta: urlOferta || undefined,
        url_postular: urlPostular || undefined,
        puesto,
        empresa,
        usuario_id: usrAct?.usuario_id || undefined,
        correo_vacantes: usrAct?.correo_vacantes || undefined,
        cv_id: cvSeleccionado && cvSeleccionado !== "automatico" ? String(cvSeleccionado) : "automatico",
        enviar: Boolean(enviarReal),
        test_campos_extra: false,
        headless: true,
      },
      (statusMsg) => {
        if (abortCtrl.signal.aborted || estaAutomatizacionCancelada(uidDisparo, infoVac, jobIdLocal)) {
          return;
        }
        publicarEstadoVacante({
          estadoAuto: "running",
          mensajeAuto: statusMsg,
        });
      },
      {
        signal: abortCtrl.signal,
        onJobStarted: (startData, usedBase) => {
          if (startData?.job_id) {
            jobIdLocal = String(startData.job_id);
            if (abortCtrl.signal.aborted || estaAutomatizacionCancelada(uidDisparo, infoVac, jobIdLocal)) {
              interrumpirEjecucionAuto(uidDisparo, infoVac, jobIdLocal);
              cancelarAplicacionAutomatica(
                {
                  jobId: jobIdLocal,
                  usuarioId: uidDisparo,
                  vacanteKey: startData.vacante_key || claveDisparo,
                  idOferta,
                  urlOferta,
                  urlPostular,
                  puesto,
                  empresa,
                },
                usedBase || ""
              ).catch(() => {});
              return;
            }
            registrarJobPollerLocal(jobIdLocal);
            publicarEstadoVacante({
              estadoAuto: "running",
              jobId: jobIdLocal,
              vacante_key: startData.vacante_key || "",
            });
          }
        },
      }
    );

    if (abortCtrl.signal.aborted || res?.cancelado || estaAutomatizacionCancelada(uidDisparo, infoVac, jobIdLocal)) {
      interrumpirEjecucionAuto(
        uidDisparo,
        infoVac,
        jobIdLocal,
        res?.error || "Automatización interrumpida por el usuario."
      );
      return res;
    }

    const estBdResp = res?.estado_vacante_bd || res?.resultado?.estado_vacante_bd || null;
    if (estBdResp && usrAct?.usuario_id) {
      guardarEstadoLocalVacante(usrAct.usuario_id, infoVac, estBdResp);
      if (estBdResp.bloqueada && typeof onBloqueoLocal === "function") {
        onBloqueoLocal(estBdResp);
      }
    }

    if (res?.ok && res?.resultado) {
      const post = res.resultado.resultado_postulacion || {};
      const cuentaPlat = res.resultado.estado_cuenta_plataforma || res.estado_cuenta_plataforma || null;
      const base = res.usedBase || "";
      const capturas = (res.resultado.capturas_web || []).map((c) => ({
        ...c,
        fullUrl: `${base}${c.url}`,
      }));
      let cuentaInfo = "";
      if (cuentaPlat?.correo_usado) {
        if (cuentaPlat.reutilizo_estado_guardado) {
          cuentaInfo = `Sesión guardada reutilizada (${cuentaPlat.correo_usado})`;
        } else if (cuentaPlat.cuenta_creada) {
          cuentaInfo = `Cuenta nueva creada en ${nombrePortalUi} y guardada (${cuentaPlat.correo_usado})`;
        } else if (cuentaPlat.cuenta_existia) {
          cuentaInfo = `Cuenta existente verificada y guardada (${cuentaPlat.correo_usado})`;
        } else {
          cuentaInfo = `Correo usado: ${cuentaPlat.correo_usado}`;
        }
      }

      const fuePostulada = Boolean(post.enviado || post.ya_postulada || estBdResp?.postulada);
      if (fuePostulada && usrAct?.usuario_id && !estBdResp) {
        const estExito = {
          vacante_key: claveDisparo,
          id_oferta: idOferta || "",
          bloqueada: true,
          postulada: true,
          imposible: false,
          intentos_fallidos: 0,
          motivo_codigo: "ya_postulada",
          mensaje: "Ya te postulaste con éxito a esta vacante.",
        };
        guardarEstadoLocalVacante(usrAct.usuario_id, infoVac, estExito);
        if (typeof onBloqueoLocal === "function") {
          onBloqueoLocal(estExito);
        }
      }

      if (typeof setUsuario === "function" && (cuentaPlat || fuePostulada)) {
        setUsuario((prev) => {
          if (!prev) return prev;
          const aplicadasActuales = Array.isArray(prev.vacantes_aplicadas_ids)
            ? [...prev.vacantes_aplicadas_ids]
            : [];
          const idNuevo = estBdResp?.id_oferta || idOferta;
          if (fuePostulada && idNuevo && !aplicadasActuales.includes(String(idNuevo))) {
            aplicadasActuales.push(String(idNuevo));
          }
          return {
            ...prev,
            vacantes_aplicadas_ids: aplicadasActuales,
            plataformas_cuentas: cuentaPlat
              ? {
                  ...(prev.plataformas_cuentas || {}),
                  [portalKey]: {
                    ...(prev.plataformas_cuentas?.[portalKey] || {}),
                    ...cuentaPlat,
                    registrada: Boolean(cuentaPlat?.registrada ?? true),
                  },
                }
              : prev.plataformas_cuentas,
            plataformas_registradas: cuentaPlat
              ? {
                  ...(prev.plataformas_registradas || {}),
                  [portalKey]: Boolean(cuentaPlat?.registrada ?? true),
                }
              : prev.plataformas_registradas,
          };
        });
      }

      const cvUsadoInfo = res?.cv_usado || res?.resultado?.cv_usado || null;
      publicarEstadoVacante({
        estadoAuto: "done",
        jobId: "",
        pideDatosPerfil: false,
        noCumpleRequisitosInfo: null,
        requiereAccesoManual: null,
        resultadoAuto: {
          url: res.url_objetivo || post.vacante_url || urlOferta,
          enviado: fuePostulada,
          modo: post.modo || "",
          cuentaInfo,
          cvUsado: cvUsadoInfo,
          correoPreview: res.resultado.correo_preview || post.correo_preview || null,
          detalle:
            post.motivo_pausa ||
            (fuePostulada
              ? "Postulación enviada con éxito y registrada para evitar duplicados."
              : "Vista previa lista antes del envío."),
          capturaUrl: capturas[capturas.length - 1]?.fullUrl || "",
        },
        mensajeAuto: fuePostulada
          ? `Postulación enviada con éxito para "${post.titulo || puesto}".`
          : `Prueba lista (pre-envío) en "${post.titulo || puesto}".`,
      });
    } else if (res?.perfil_plataforma_pendiente || res?.resultado?.estado === "perfil_plataforma_pendiente") {
      publicarEstadoVacante({
        estadoAuto: "error",
        jobId: "",
        pideDatosPerfil: true,
        pendienteEnviarReal: Boolean(enviarReal),
        mensajeAuto:
          res?.error ||
          res?.resultado?.detalle ||
          `Completa los datos requeridos para activar tu perfil en ${nombrePortalUi}.`,
      });
    } else if (
      res?.no_cumple_requisitos ||
      res?.resultado?.no_cumple_requisitos ||
      res?.resultado?.estado === "no_cumple_requisitos"
    ) {
      const reqsList = Array.isArray(res?.requisitos_faltantes)
        ? res.requisitos_faltantes
        : Array.isArray(res?.resultado?.requisitos_faltantes)
          ? res.resultado.requisitos_faltantes
          : [];
      const cvUsado = res?.cv_usado || res?.resultado?.cv_usado || null;
      publicarEstadoVacante({
        estadoAuto: "error",
        jobId: "",
        pideDatosPerfil: false,
        noCumpleRequisitosInfo: {
          requisitosFaltantes: reqsList,
          cvUsado,
        },
        mensajeAuto:
          res?.error ||
          res?.resultado?.detalle ||
          `Tu currículum actual aún no cumple todos los requisitos exigidos en ${nombrePortalUi}.`,
      });
    } else if (
      res?.requiere_acceso_manual ||
      ["captcha_registro_requerido", "perfil_en_uso"].includes(res?.codigo_estado || res?.resultado?.estado) ||
      ((portalKey === "aldaba" || portalKey === "tuempleord") &&
        (res?.codigo_estado || res?.resultado?.estado) === "pendiente_validacion_correo")
    ) {
      const codManual = res?.codigo_estado || res?.resultado?.estado || "captcha_registro_requerido";
      publicarEstadoVacante({
        estadoAuto: "error",
        jobId: "",
        pideDatosPerfil: false,
        requiereAccesoManual: {
          portal: nombrePortalUi,
          portalKey,
          correo: usrAct?.correo_vacantes || "",
          codigo: codManual,
          pendienteEnviarReal: Boolean(enviarReal),
          abierto: codManual === "perfil_en_uso",
          aviso: "",
        },
        mensajeAuto:
          res?.error ||
          res?.resultado?.detalle ||
          `Completa tu activación manual en ${nombrePortalUi} para continuar.`,
      });
    } else {
      const cuentaPlatErr = res?.estado_cuenta_plataforma;
      if (typeof setUsuario === "function" && cuentaPlatErr && (cuentaPlatErr.ya_registrado || cuentaPlatErr.registrada)) {
        setUsuario((prev) => {
          if (!prev) return prev;
          return {
            ...prev,
            plataformas_cuentas: {
              ...(prev.plataformas_cuentas || {}),
              [portalKey]: {
                ...(prev.plataformas_cuentas?.[portalKey] || {}),
                ...cuentaPlatErr,
                registrada: true,
              },
            },
            plataformas_registradas: {
              ...(prev.plataformas_registradas || {}),
              [portalKey]: true,
            },
          };
        });
      }
      const msgErr = estBdResp?.mensaje || res?.error || "La automatización no pudo completar la postulación.";
      publicarEstadoVacante({
        estadoAuto: "error",
        jobId: "",
        pideDatosPerfil: false,
        requiereAccesoManual: null,
        mensajeAuto: msgErr,
      });
    }
    return res;
  } catch (err) {
    if (
      err?.aborted ||
      err?.name === "AbortError" ||
      abortCtrl.signal.aborted ||
      estaAutomatizacionCancelada(uidDisparo, infoVac, jobIdLocal)
    ) {
      interrumpirEjecucionAuto(uidDisparo, infoVac, jobIdLocal);
      return null;
    }
    const msg = err?.message || "Error al ejecutar la automatización.";
    const esEnCurso = err?.status === 409 && /automatizaci[oó]n en curso/i.test(msg);
    if (esEnCurso) {
      publicarEstadoVacante({
        estadoAuto: "running",
        mensajeAuto: msg,
      });
      if (uidDisparo) {
        sincronizarTrabajosActivosUsuario(uidDisparo);
      }
    } else {
      publicarEstadoVacante({
        estadoAuto: "error",
        jobId: "",
        mensajeAuto: msg,
      });
      if (err?.status === 409 && usrAct?.usuario_id) {
        const esYaPost = /ya te postulaste/i.test(msg);
        const estBloq = {
          vacante_key: claveDisparo,
          id_oferta: idOferta || "",
          bloqueada: true,
          postulada: esYaPost,
          imposible: !esYaPost && /imposible/i.test(msg),
          intentos_fallidos: /2 intentos/i.test(msg) ? 2 : 0,
          motivo_codigo: esYaPost ? "ya_postulada" : "bloqueada",
          mensaje: msg,
        };
        guardarEstadoLocalVacante(usrAct.usuario_id, infoVac, estBloq);
        if (typeof onBloqueoLocal === "function") {
          onBloqueoLocal(estBloq);
        }
      }
    }
    return null;
  } finally {
    liberarAbortControllerAuto(uidDisparo, infoVac, abortCtrl);
    if (jobIdLocal) {
      liberarJobPollerLocal(jobIdLocal);
    }
  }
}

/**
 * Interrumpe la automatización en curso para una vacante desde cualquier vista.
 */
export function interrumpirAutomatizacionVacante({ infoVac, usuario = null, ejecAct = null } = {}) {
  if (!infoVac) return;
  const uidActual = usuario?.usuario_id || "";
  const actual = ejecAct || obtenerEstadoEjecucionAuto(uidActual, infoVac);
  const jidActivo = String(actual?.jobId || "").trim();
  const claveFallback = obtenerClavesVacanteLocal(infoVac)[0];
  interrumpirEjecucionAuto(
    uidActual,
    infoVac,
    jidActivo,
    "Automatización interrumpida por el usuario."
  );
  cancelarAplicacionAutomatica({
    jobId: jidActivo,
    usuarioId: uidActual,
    vacanteKey: actual?.vacante_key || claveFallback,
    idOferta: infoVac.idOferta || "",
    urlOferta: infoVac.urlOferta || "",
    urlPostular: infoVac.urlPostular || "",
    puesto: infoVac.puesto || "",
    empresa: infoVac.empresa || "",
  }).catch(() => {});
}

/**
 * Abre la ventana manual de Google Chrome para verificar acceso en Computrabajo o Aldaba.
 */
export async function abrirChromeManualVacante({ infoVac, requiereAccesoManual = null, usuario = null } = {}) {
  if (!infoVac) return;
  const uidActual = usuario?.usuario_id || "";
  const { portalKey, nombrePortalUi } = resolverContextoPortalVacante(infoVac);
  const pKey = requiereAccesoManual?.portalKey || portalKey || "computrabajo";
  const pNombre = requiereAccesoManual?.portal || (pKey === "aldaba" ? "Aldaba" : nombrePortalUi);
  try {
    const payload = {
      usuario_id: uidActual || undefined,
      correo_vacantes: usuario?.correo_vacantes || undefined,
      url_objetivo: pKey === "aldaba" ? infoVac.urlOferta || undefined : undefined,
    };
    const resp =
      pKey === "aldaba"
        ? await abrirAccesoManualAldaba(payload)
        : await abrirAccesoManualComputrabajo(payload);
    guardarEstadoEjecucionAuto(uidActual, infoVac, {
      requiereAccesoManual: {
        ...(requiereAccesoManual || { portal: pNombre, portalKey: pKey, correo: usuario?.correo_vacantes || "" }),
        abierto: true,
        codigo: "perfil_en_uso",
        aviso:
          resp?.mensaje ||
          `Se abrió Chrome en ${pNombre}. Completa la verificación y tu registro/login, cierra esa ventana de Chrome y luego pulsa 'Ya activé mi cuenta / Reintentar'.`,
      },
    });
  } catch (err) {
    guardarEstadoEjecucionAuto(uidActual, infoVac, {
      requiereAccesoManual: {
        ...(requiereAccesoManual || { portal: pNombre, portalKey: pKey, correo: usuario?.correo_vacantes || "" }),
        aviso: err?.message || `No se pudo abrir la ventana de Chrome para ${pNombre}.`,
      },
    });
  }
}

/**
 * Reconecta Gmail OAuth y reintenta automáticamente la postulación en caso de éxito.
 */
export async function reconectarOAuthVacante({
  infoVac,
  ofertaObj = null,
  requiereAccesoManual = null,
  usuario = null,
  setUsuario = null,
  refrescarUsuario = null,
  cvSeleccionado = "automatico",
} = {}) {
  if (!infoVac) return;
  const uidActual = usuario?.usuario_id || "";
  const { portalKey, nombrePortalUi } = resolverContextoPortalVacante(infoVac);
  const correoPersonal = (usuario?.correo_personal || "").trim();
  const correoSugerido = (usuario?.correo_vacantes || requiereAccesoManual?.correo || "").trim();
  if (!correoPersonal) {
    guardarEstadoEjecucionAuto(uidActual, infoVac, {
      requiereAccesoManual: {
        ...(requiereAccesoManual || { portal: nombrePortalUi, portalKey, correo: correoSugerido }),
        aviso: "Falta tu correo personal en la sesión actual; recarga la página o vuelve a iniciar sesión para reconectar Gmail OAuth.",
      },
    });
    return;
  }

  let popup = null;
  try {
    popup = window.open(
      "about:blank",
      "autoempleo_oauth_popup",
      "width=540,height=680,menubar=no,toolbar=no,location=yes"
    );
    const inicio = await iniciarOAuthCorreoVacantes({
      proveedor: "google",
      correoPersonal,
      correoSugerido,
    });
    const { flow_id: flowId, auth_url: authUrl, usedBase } = inicio || {};
    if (!flowId || !authUrl) {
      throw new Error("No se pudo iniciar la autorización OAuth en el backend.");
    }
    if (popup && !popup.closed) {
      popup.location.href = authUrl;
    } else {
      popup = window.open(authUrl, "_blank", "noopener");
    }
    const deadline = Date.now() + 180000;
    while (Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, 950));
      const st = await consultarEstadoOAuthCorreo(flowId, usedBase);
      if (st?.status === "done") {
        try {
          if (popup && !popup.closed) popup.close();
        } catch {
          // ignore cross-origin close
        }
        if (!st.ok) {
          throw new Error(st.motivo || "La autorización OAuth no se completó.");
        }
        const emailOk = st.correo_autorizado || correoSugerido;
        let usrActResp = usuario;
        if (uidActual && uidActual !== "default_user") {
          const respUpd = await actualizarCorreoVacantesUsuario(uidActual, {
            correoVacantes: emailOk,
            oauthProveedor: st.proveedor || "google",
            oauthFlowId: flowId,
          });
          if (respUpd?.usuario) {
            usrActResp = respUpd.usuario;
            if (typeof setUsuario === "function") setUsuario(respUpd.usuario);
          }
        }
        guardarEstadoEjecucionAuto(uidActual, infoVac, {
          requiereAccesoManual: null,
          mensajeAuto: `Gmail OAuth reconectado para ${emailOk}. Reintentando automatización...`,
        });
        await ejecutarAutomatizacionVacante({
          infoVac,
          ofertaObj,
          usuario: usrActResp,
          setUsuario,
          refrescarUsuario,
          cvSeleccionado,
          enviarReal: Boolean(requiereAccesoManual?.pendienteEnviarReal ?? true),
          usuarioOverride: usrActResp,
        });
        return;
      }
    }
    throw new Error("Tiempo de espera agotado esperando la autorización de Google.");
  } catch (err) {
    try {
      if (popup && !popup.closed) popup.close();
    } catch {
      // ignore
    }
    guardarEstadoEjecucionAuto(uidActual, infoVac, {
      requiereAccesoManual: {
        ...(requiereAccesoManual || { portal: nombrePortalUi, portalKey, correo: correoSugerido }),
        aviso: err?.message || "No se pudo reconectar Gmail OAuth.",
      },
    });
  }
}

/**
 * Guarda los datos personales faltantes del perfil y reintenta la automatización pendiente.
 */
export async function guardarDatosPerfilYReintentarVacante({
  infoVac,
  ofertaObj = null,
  usuario = null,
  setUsuario = null,
  refrescarUsuario = null,
  cvSeleccionado = "automatico",
  enviarReal = true,
  genero = "",
  fechaNacimiento = "",
  tipoDocumento = "Cédula",
  numeroDocumento = "",
  nacionalidad = "DOMINICANA",
} = {}) {
  if (!infoVac || !usuario?.usuario_id) return false;
  const { esEmpleateYa } = resolverContextoPortalVacante(infoVac);
  const necesitaDoc = esEmpleateYa && !usuario?.tiene_numero_documento;
  const numDocLimpio = (numeroDocumento || "").replace(/[\s-]+/g, "").trim();

  if (!genero || !fechaNacimiento) {
    guardarEstadoEjecucionAuto(usuario.usuario_id, infoVac, {
      estadoAuto: "error",
      mensajeAuto: "Selecciona tu género y tu fecha de nacimiento.",
      pideDatosPerfil: true,
    });
    return false;
  }
  if (esEmpleateYa && ((necesitaDoc && !numDocLimpio) || !nacionalidad.trim())) {
    guardarEstadoEjecucionAuto(usuario.usuario_id, infoVac, {
      estadoAuto: "error",
      mensajeAuto: "Para Empléate Ya, indica tu tipo y número de documento (sin guiones) y nacionalidad.",
      pideDatosPerfil: true,
    });
    return false;
  }

  try {
    const payloadDatos = {
      genero,
      fechaNacimiento,
    };
    if (esEmpleateYa) {
      payloadDatos.tipoDocumento = tipoDocumento;
      payloadDatos.nacionalidad = nacionalidad.trim().toUpperCase();
      if (numDocLimpio) {
        payloadDatos.numeroDocumento = numDocLimpio;
      }
    }
    const resp = await actualizarPerfilDatosUsuario(usuario.usuario_id, payloadDatos);
    const uAct = resp?.usuario || {
      ...usuario,
      genero,
      fecha_nacimiento: fechaNacimiento,
      ...(esEmpleateYa
        ? {
            tipo_documento: tipoDocumento,
            nacionalidad: nacionalidad.trim().toUpperCase(),
            tiene_numero_documento: Boolean(usuario?.tiene_numero_documento || numDocLimpio),
          }
        : {}),
    };
    if (typeof setUsuario === "function") {
      setUsuario(uAct);
    }
    guardarEstadoEjecucionAuto(usuario.usuario_id, infoVac, { pideDatosPerfil: false });
    await ejecutarAutomatizacionVacante({
      infoVac,
      ofertaObj,
      usuario: uAct,
      setUsuario,
      refrescarUsuario,
      cvSeleccionado,
      enviarReal: Boolean(enviarReal),
      usuarioOverride: uAct,
    });
    return true;
  } catch (err) {
    guardarEstadoEjecucionAuto(usuario.usuario_id, infoVac, {
      estadoAuto: "error",
      mensajeAuto: err?.message || "No se pudieron guardar tus datos.",
      pideDatosPerfil: true,
    });
    return false;
  }
}
