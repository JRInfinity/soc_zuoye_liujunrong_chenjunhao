"""Generate calculated tables and figure sources locally from compact evidence only."""
from checks import *
import selftest, ledger, receipts, permutation, phase41, phase42, graphics, timeline, probes, plot42, reader

def run():
    require(__debug__,'Do not disable assertions')
    selftest.run()
    probes.test()
    import c4,sources,matching,layouts,drain,directed,closed,attribution,width
    width.test()
    attribution.tests()
    closed.tests()
    directed.test()
    layouts.tests()
    drain.tests()
    c4.test()
    matching.tests()
    sources.test()
    import catalog,locator
    receipts.verify([(k,) for k in catalog.RECEIPTS]+([('seal',)] if (IN/'seal/csv_fingerprints.csv').is_file() else []))
    permutations=permutation.generate()
    permutation.verify_probes(permutations,'42V/seed_fingerprints.csv','ab')
    ledger.audit41()
    T,src,dev=phase41.generate()
    require(repr(T)=='5.349676061813812')
    dev42=phase42.dev(T,src,dev)
    ledger.audit42d(T)
    validation=phase42.validation(T)
    ledger.audit42v(validation)
    g,events,counts,traces=drain.generate()
    require(g==10,'transition guard')
    matched,changes,detail,partitions=matching.evaluate(T,dev42)
    import pulse_audit,pulseplot
    rec,pulses=probes.generate(g)
    width_us,approved,_=probes.choose_width(rec)
    require((width_us,approved)==(50,True),'measurement width before C4')
    pulse_audit.evaluate(rec,pulses,g)
    import ten,direction_review
    ten.test()
    ten.evaluate('43B')
    direction_review.test()
    import directed_audit,directed_contrasts,edgeproof
    directed_contrasts.test()
    edgeproof.test()
    import concentration
    concentration.test()
    pulseplot.pulseplot()
    limits=width.calibrate()
    require(limits['he']==138 and limits['hl']==346)
    width.corroborate()
    closed.dependencies()
    c4runs,c4profiles,c4events=c4.evaluate(g,width_us,T)
    closed.analyze(c4runs,c4profiles,c4events,g)
    closed.crosscheck()
    import contrast43
    contrast43.generate(c4runs,c4profiles,c4events)
    import closedplot
    closedplot.compare()
    closedplot.costs()
    import width_review,widthplot
    coverage=width.evaluate(g)
    width_review.evaluate(*coverage)
    widthplot.figure()
    effects,predict,dose=sources.generate(rec,g)
    attribution.evaluate_a(rec,effects)
    import source_review,sourceplot
    source_review.generate(effects,predict)
    import source_audit
    source_audit.verify_a()
    ten.full_cost('44A',ten.evaluate('44A'))
    sourceplot.grants()
    sourceplot.direction()
    import layout_review
    laid_out,swaps=layouts.generate()
    attribution.evaluate_b()
    ten.full_cost('44B',ten.evaluate('44B'))
    layout_review.evaluate(permutations,laid_out,swaps)
    import layout_plot
    layout_plot.swap()
    layout_plot.waits()
    if '44C' in catalog.RECEIPTS:
        permutation.verify_directed(permutations)
        broad=directed.evaluate()
        review=direction_review.evaluate(*broad)
        directed_audit.evaluate(broad[0],broad[3],review[3])
        edgeproof.verify(indexed(load('44C/summary.csv'),'case'),broad[3])
        directed_contrasts.verify(broad[0],broad[2])
        import probe_order
        probe_order.evaluate()
        concentration.analyze(broad[0])
        concentration.figure()
        if (IN/'44C/mapping_service.csv').is_file() or (IN/'seal/fixed28_banks.csv').is_file():
            import placement_service
            placement_service.evaluate()
        import directed_plot
        directed_plot.generate()
    import gateplots
    gateplots.ledger()
    gateplots.tails()
    plot42.validation()
    plot42.alignment()
    plot42.sampling()
    graphics.overview41()
    timeline.figure(timeline.study41())
    launches,batches=catalog.catalog()
    locator.index(launches)
    import master
    master.evaluate()
    import mean_plot
    mean_plot.draw()
    import seal_review
    seal_review.run()
    import casecheck
    casecheck.test()
    import across
    across.evaluate(full='44C' in catalog.RECEIPTS)
    import across_plot
    across_plot.figure()
    import topology
    topology.path_diagram()
    reader.build()
    import pulse_reader
    pulse_reader.build()
    import booklet
    booklet.build()
    print('Generated tables and editable figures from measured inputs.')
if __name__=='__main__':run()
